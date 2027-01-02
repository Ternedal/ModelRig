# Unified U3: the same task on every device

Under #2264, requirements in Ternedal/Kaliv#2, register entry J4 in #2541. Brought forward by the owner on 1/1-2027
(#2264 comment 8286670012): in the next candidate together with the rest of U1 to U5. Everything here is off unless
`KALIV_AGENT3_ENABLED=1`, and nothing here changes that. All data in tests is synthetic.

## 1. Audit, on `main` `a070ba96`

| Question | Answer in the code |
|---|---|
| Is there one durable task with an id? | Yes: the Agent 3 run, in the worker's `kaliv-agent3.db`. No second store is added. |
| Does it have a revision that only goes up? | Yes, kept by triggers in the database, and read with the run and its history in one transaction (#2509). |
| Do the apps show it, and refuse an older one? | Yes, both, also after the app is started again (#2515). |
| Is it there after a restart of the rig? | Yes. A read that was cut off goes on, in the same task. |
| Which tasks? | The ones on the task surface: reads on the rig itself. No cloud, no documents, no memory, and nothing that must be approved. |
| Can another device find it? | **No.** Each app knows only its own last task. A list was written in December and put away, because nothing said who may see what. |
| Who can open it with its id? | Before section 2: **every paired device**, to see it and to stop it. |
| Is it in the rig's backup? | Yes, `agent3-runs.db`. (Whose each task is comes in the same file with section 2.) |

## 2. Slice M1a: whose a task is

- **A task belongs to the paired device that planned it.** It is written before the task is there, so a task is never
  without it, also if the start is cut off. A task does not change hands.
- **The device that started a task needs no grant for it.**
- **Another device needs the grant `tasks`** (`store.SetTasksGrant`): the same model as conversations and personal memory,
  one installation, default deny, and no other grant implies it. It gives two things: to **see** tasks, and to **stop**
  them. It does not let a device approve, resume, retry or change another's task, and it starts none. (A read that a restart cut off
  goes on when somebody who may see the task asks for it, as before.)
- **Who asks.** The backend says it after the token is checked, in two headers of its own that are never copied from a
  client, and reads the grant for each request. The task surface is only asked of a worker on the same machine.
- **Without it the answer is 404**, the same as for a task that is not there, at every door and whatever was sent.
- **Every door.** The developer routes for runs have the same rule for a task, in the list as well. Runs of their own are
  not tasks, and are as they were. A change to a task's plan (`replan-previews/…/apply`) is refused before it is used up.
  The backend looks at a confirmation only after the worker has said that the device may change that run.
- **A task is not retried on the developer routes**, also not by its own device (409): the copy would be a run that
  everybody may see, with what the task was asked in it. Plan it again.
- **A plan is started by the device that made it.** Another one cannot start it, does not use it up by trying, and has the
  same answer as for a plan that is not there, however the rig is just then.
- **A task from before this has no owner that is known.** It can be seen, at any door, only with the grant, also by the
  device that started it. Nobody's is guessed, also not from who has its id or its plan's.
- **Every run says what it is.** From this version each run is written with a device, or as not a task. One that says
  nothing was made by an older version, also if the rig goes back to it for a while. Such a run is settled when the worker
  starts, and never as open to everybody on a doubt:
  - its history says it is a task, or a plan for a task had begun it: a task without a known owner;
  - it was made from another run (retry): what that one is. If that one is gone: a task without a known owner;
  - its history says once, and word for word as they write it, that the developer routes or a campaign made it: not a
    task, and as before;
  - anything else, also what cannot be read: a task without a known owner. A run of the developer's that does not say so
    itself (one that was blocked at once, for instance) is then seen only with the grant.
- **A run that cannot be read** is 404 like any other to who may not see it. Who has the grant gets an error for it.
- **When the rig is upgraded to this:**

  | What the older version left | What becomes of it |
  |---|---|
  | A plan that was not started | It is refused. The device makes a new one |
  | A start that had not become a task | It is refused when the worker starts, and never runs |
  | A start that had become a task, ended or not | The task, its id, revision and history are as they were. Asked for with the plan again, a device with the grant gets that task; another gets 409 `task_owner_unknown`, and the plan is kept until the grant is given. A read that was cut off goes on then, in the same task |

What is already sent when a grant is taken back cannot be called back; the next request is refused.

## 3. Slices M1b and M1c: giving the grant, and the list

Decided by the owner on 2/1-2027 (#2541 comment 8313348262). Recorded in
[the DC-L16 transition](../devcontrol/dc-l16/task-routes-transition.json).

- **The grant is given on the rig.** `PUT` and `DELETE /api/v1/admin/devices/{id}/grants/tasks`, as for conversations
  and memory: only with `KALIV_TASKS_GRANT_ADMIN=1`, from the rig itself, with `X-Admin-Key` against
  `MODELRIG_ADMIN_KEY`, and written in the log (`audit=tasks_grant`). A device cannot give it to itself, and it gives no
  other grant. It can be given before tasks are switched on. Taken back, it holds from the next request.
- **The list.** `GET /api/v1/experimental/agent3/task/runs`: the device's own tasks, and with the grant all that the task
  surface can open. The last begun first.
- **What it says of each:** `task_id`, `revision`, `state` with `presentation` as in the task itself, `created_at` and
  `updated_at`. **Not what was asked, and not whose it is.** To see what was asked, the task is opened.
- **Pages:** `limit` (1 to 50, 20 if not said) and `before`, which is the `next_before` of the page before. The order is when
  a task was begun, so a task that changes meanwhile does not move. A `before` that the device may not see is 404.
- It is there also when the task surface is not open for new tasks, as the task itself is.

## 4. What is left

| Slice | What | Waits for |
|---|---|---|
| M2 | Both apps: the list, open a task from another device with its history, stop it, and say why if access is missing | The look with Experience |
| M3 | The journey through the real processes, `tests/backend_tasks_journey.py`. There now: two devices, the rig killed in the middle of a task, the grant given and taken back, a phone that is paired again, tasks without a known owner. The grant goes by the operator's way, and the list is asked each time. Left: the apps | M2 |
| M4 | The steps for the rig day, and `tasks` in the trial kit | M2, M3, Foundation |

**To know before the rig day:** the task surface opens only when the rig's own evidence for Agent 3 is there and belongs to
the version that runs. The trial kit must make that for the version to be tried, or there is no task to follow.

## 5. Not in U3

Tasks that write, search the web or use the cloud; approving from another device; research tasks and "remind me" (X-A01 to
X-A04 in #2541), which build on this.
