"""What every type that reads its nested document once has to keep (#1682).

The reference is the way it was: read the nested document, then build the object the
ordinary way, where it is read again. Both ways must give the same object, or the same
whole chain of errors.
"""
from __future__ import annotations

import copy
from collections import OrderedDict
from dataclasses import fields, replace
from unittest import mock

WRONG = [None, True, False, 1, 1.0, "x", "0" * 64, "2027-01-01T00:00:00Z", ["x"], ("x",), {}, float("nan")]


class Text(str):
    """Equal to everything, as a hostile subclass could be."""

    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False

    __hash__ = str.__hash__


def places(value, path=()):
    yield path, value
    if isinstance(value, dict):
        for key in value:
            yield from places(value[key], path + (key,))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from places(item, path + (index,))


def changed(document, path, change):
    out = copy.deepcopy(document)
    where = out
    for step in path[:-1]:
        where = where[step]
    change(where, path[-1])
    return out


def put(value):
    return lambda where, key: where.__setitem__(key, value)


def verdict(read, value):
    try:
        out = read(value)
    except Exception as exc:  # noqa: BLE001 - the whole chain is compared
        chain = []
        while exc is not None:
            chain.append((type(exc), str(exc)))
            exc = exc.__cause__
        return chain
    return type(out), out.to_dict(), out.sha256


class SingleReadChecks:
    """Mixin. Set: value (a real object), field (its nested one), hash_field, single_read."""

    value = field = hash_field = single_read = None
    # How often the ordinary constructor reads the nested object again.
    constructor_reads = 1

    @property
    def kind(self):
        return type(self.value)

    @property
    def nested(self):
        return type(getattr(self.value, self.field))

    def ordinary(self, value):
        """from_mapping as it was: with no plain copy it takes the ordinary way."""
        with mock.patch.dict(self.kind.from_mapping.__func__.__globals__, plain_json_copy=lambda _: None):
            return self.kind.from_mapping(value)

    def same(self, value, label):
        want, got = verdict(self.ordinary, value), verdict(self.kind.from_mapping, value)
        self.assertEqual(want, got, label)
        return want

    def reads(self):
        return mock.patch.object(self.nested, "from_mapping", wraps=self.nested.from_mapping)

    def count(self, call):
        with self.reads() as read:
            call()
        return read.call_count

    def document(self):
        return self.value.to_dict()

    def test_nested_is_read_once_from_json_and_again_from_a_caller(self):
        self.assertEqual(self.kind.from_mapping(self.document()), self.value)
        once = self.count(lambda: self.kind.from_mapping(self.document()))
        again = self.constructor_reads
        self.assertEqual(once, 1)
        self.assertEqual(self.count(lambda: self.ordinary(self.document())), 1 + again)
        self.assertEqual(self.count(lambda: replace(self.value)), again)
        self.assertEqual(
            self.count(lambda: self.kind(**{f.name: getattr(self.value, f.name) for f in fields(self.kind)})), again
        )

    def test_the_document_changed_in_every_way(self):
        document = self.document()
        paths = [path for path, _ in places(document) if path]
        rejected = 0
        # Every place in this layer. The nested document is untouched, so its reading is
        # answered with the real object: it is this layer's own checks that are compared.
        with mock.patch.object(self.nested, "from_mapping", return_value=getattr(self.value, self.field)):
            for path in [path for path in paths if len(path) == 1 and path[0] != self.field]:
                for value in WRONG:
                    rejected += isinstance(self.same(changed(document, path, put(value)), (path, value)), list)
        self.assertGreater(rejected, 200)
        for path in [path for path in paths if len(path) == 1]:
            self.same(changed(document, path, lambda where, key: where.pop(key)), (path, "gone"))
        self.same({**document, "extra": 1}, "extra")
        # Further in is the nested type's own reading, which is the same code both ways: a
        # sample, read for real.
        inner = [path for path in paths if len(path) > 1]
        for path in [(self.field,)] + inner[:: max(1, len(inner) // 25)]:
            for value in (None, "x"):
                self.same(changed(document, path, put(value)), (path, value))
            self.same(changed(document, path, lambda where, key: where.pop(key)), (path, "gone"))

    def test_two_faults_give_the_same_first_error(self):
        document = self.document()
        with mock.patch.object(self.nested, "from_mapping", return_value=getattr(self.value, self.field)):
            for first in document:
                for second in (self.field, self.hash_field):
                    self.same(changed(changed(document, (first,), put(7)), (second,), put("wrong")), (first, second))

    def test_input_that_is_not_plain_json_takes_the_ordinary_way(self):
        document = self.document()
        taken = 0
        with mock.patch.object(self.nested, "from_mapping", return_value=getattr(self.value, self.field)) as read:
            for name, value in document.items():
                if isinstance(value, str):
                    odd = {**document, name: Text(value)}
                    self.same(odd, name)
                    read.reset_mock()
                    if type(verdict(self.kind.from_mapping, odd)) is tuple:
                        self.assertEqual(read.call_count, 1 + self.constructor_reads, name)
                        taken += 1
        self.assertGreater(taken, 0)
        self.same(OrderedDict(document), "another mapping")
        self.same({**document, self.field: OrderedDict(document[self.field])}, "another nested mapping")

    def test_too_deep_too_large_or_in_a_circle_is_refused_as_before(self):
        deep = []
        for _ in range(5000):
            deep = [deep]
        circle = []
        circle.extend([circle, circle])
        for label, value in (("deep", deep), ("circle", circle), ("large", [0] * 100_000)):
            for path in ((self.field, "extra"), (self.field, "schema"), (self.hash_field,)):
                document = self.document()
                where = document
                for step in path[:-1]:
                    where = where[step]
                where[path[-1]] = value
                refused = self.same(document, (label, path))
                self.assertIsInstance(refused, list)
                self.assertNotIn(RecursionError, [kind for kind, _ in refused])

    def test_the_limits_leave_room_for_a_real_document(self):
        found = list(places(self.document()))
        self.assertLess(len(found) * 3, self.single_read._PLAIN_MAX_VALUES)
        self.assertLess(max(len(path) for path, _ in found) * 2, self.single_read._PLAIN_MAX_DEPTH)
        self.assertIsNotNone(self.single_read.plain_json_copy(self.document()))

    def test_a_subclass_is_built_the_ordinary_way(self):
        child = type("Child", (self.kind,), {})
        with self.reads() as read:
            self.assertIs(type(child.from_mapping(self.document())), child)
            self.assertEqual(read.call_count, 1 + self.constructor_reads)

    def test_objects_are_new_and_do_not_follow_their_source(self):
        document = self.document()
        one, two = self.kind.from_mapping(document), self.kind.from_mapping(document)
        self.assertIsNot(one, two)
        self.assertIsNot(getattr(one, self.field), getattr(two, self.field))
        before = one.sha256
        for _, value in reversed(list(places(document))):
            if isinstance(value, (dict, list)):
                value.clear()
        self.assertEqual(one.sha256, before)

    def test_a_nested_object_that_was_changed_after_it_was_built_is_refused(self):
        out = self.kind.from_mapping(self.document())
        object.__setattr__(getattr(out, self.field), "schema", "changed")
        with self.assertRaisesRegex(ValueError, "replay validation failed"):
            replace(out)

    def test_nested_is_read_from_the_copy_and_its_type_is_asked(self):
        document, seen = self.document(), []

        def read(value):
            seen.append(value)
            return object()

        with mock.patch.object(self.nested, "from_mapping", side_effect=read):
            with self.assertRaisesRegex(ValueError, "exact .* is required"):
                self.kind.from_mapping(document)
        self.assertEqual(seen, [document[self.field]])
        self.assertIsNot(seen[0], document[self.field])

    def test_every_flag_on_the_nested_object_is_asked_as_before(self):
        """A nested reader that let a wrong flag through must still be stopped here."""
        real = getattr(self.value, self.field)
        for name in (f.name for f in fields(self.nested) if type(getattr(real, f.name)) is bool):
            loose = object.__new__(self.nested)
            for f in fields(self.nested):
                object.__setattr__(loose, f.name, getattr(real, f.name))
            object.__setattr__(loose, name, not getattr(real, name))
            document = {**self.document(), self.hash_field: loose.sha256}
            with mock.patch.object(self.nested, "from_mapping", return_value=loose):
                self.same(document, name)
