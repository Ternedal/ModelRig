# Run in any clone of Ternedal/ModelRig. Writes no branch and changes no file in the checkout.
set -eu
T=4d5086ac088353737955baca9aeec78e3d415805
git fetch -q origin "$T" e3f0d058202386cd95d36d002d2fdee83d11aeec
PREV=5451b04a0d6d74bf16048386696106b0cf6c549b
for H in 6f6a854de2892a63f1e9a99931345e92d706d581 a13ae5eecbe7ce03874d087b57bffcf6541a226d 55a7a2024abbb113c055f0f96f99fd282ed21926 d9713675a77a8137ffd504fb424c69024d50930e 49e84ce72de79fefa44d852f75f7c6566750d3da ac9c7a1437134d2bf7fd7570c1bb557bdbb865ce; do
  M=$(git rev-list --first-parent --merges --parents "$PREV..$T" | grep "^[0-9a-f]* $PREV $H\$" | cut -d' ' -f1)
  A=$(git merge-tree --write-tree "$PREV" "$H" | head -1); B=$(git rev-parse "$M^{tree}")
  [ "$A" = "$B" ] && S=same || S=DIFFERENT
  echo "$S merge=$M parents=$PREV+$H tree=$B replayed=$A"
  PREV=$M
done
echo "after the merges:"; git log --reverse --format='%H parent=%P %s' "$PREV..$T"
git diff --stat "$PREV" "$T"
echo "C1's two test lines, patch id of the original and of the train's commit:"
git show e3f0d058202386cd95d36d002d2fdee83d11aeec | git patch-id --stable
git show "$T^" | git patch-id --stable
echo "test and generated files, whole delta after the merges:"
git diff "$PREV" "$T"
