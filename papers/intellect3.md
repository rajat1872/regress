# INTELLECT-3: Technical Report

Prime Intellect Team, December 2025.
[arXiv 2512.16144](https://arxiv.org/abs/2512.16144) · Day 8 of the plan (read for the
environments and infrastructure sections).

## TL;DR

- INTELLECT-3 is a 106B-parameter Mixture-of-Experts model (12B active), made by SFT and then large-scale RL on top of GLM-4.5-Air-Base, with RL on 512 H200 GPUs.
- The report is really about the **open stack** behind it: prime-rl (asynchronous RL trainer), verifiers (the environment library), the Environments Hub (where environments are published) and Prime Sandboxes (code execution at thousands of containers).
- For an environment builder the message is: package your environment as a standard installable module, and a lab can train on it with no trainer changes.

## The problem it solves

Labs that do RL on agents keep their environments and their RL infrastructure private.
Outside groups can copy a recipe from a paper but not the thing that matters most for
agentic RL: lots of tested environments plus a system that can run them at scale
(thousands of sandboxes, multi-turn rollouts, slow tool calls). INTELLECT-3 is the
attempt to ship all of it in the open and prove it works by training a strong model with it.

## Before you start: one RL step on a language model

Everything in this report is machinery for repeating one loop very fast. One step has five moves:

1. **Pick prompts.** Take some problems from the environments, for example "What is 2+3?".
2. **Generate.** The model writes several answers to each prompt. Each answer, together with
   everything that happened along the way (tool calls and their outputs), is a **rollout**.
3. **Grade.** The environment's rubric gives each rollout a **reward**: 1 for correct, 0 for wrong.
4. **Compare with siblings.** For each rollout, **advantage = its reward − the average reward of
   the rollouts for the same prompt**. Positive means "better than usual for this prompt",
   negative means "worse".
5. **Train.** One gradient step makes the tokens of positive-advantage rollouts more likely and
   those of negative-advantage rollouts less likely. The weights change, say from version θ5 to θ6.

Then θ6 has to reach whatever is writing the answers, and the loop starts again.

**Dry run.** One prompt, "What is 2+3?", four rollouts:

| rollout | answer | reward | advantage (group mean = 0.75) |
|---|---|---|---|
| 1 | 5 | 1 | +0.25 |
| 2 | 5 | 1 | +0.25 |
| 3 | 6 | 0 | −0.75 |
| 4 | 5 | 1 | +0.25 |

Training nudges "5" up and "6" down. Had all four said 5, every advantage would be 0 and this
prompt would teach nothing. That is why INTELLECT-3 filters out prompts the model always
solves, and why our Day 7 report has difficulty buckets.

INTELLECT-3 runs the same loop with bigger numbers: **256 prompts × 16 rollouts = 4,096
rollouts per step**, answers up to 65,536 tokens, about 1,500 seconds (25 minutes) per step.
Everything below is how they keep that loop busy.

## How it works

![The Environments Hub installs an environment module; prime-rl's orchestrator imports it by name, sends prompts to vLLM inference, tool calls to sandboxes and batches to the trainer, whose new weights go back to inference mid-answer](figures/environment-stack.svg)

The author writes only the module. prime-rl imports it by name, so a new environment needs no
trainer code. The dashed arrow is what makes training asynchronous: new weights reach inference
while answers are still being written (section 3).

### 1. prime-rl has three parts, on separate machines (Section 2.1.1)

| part | runs on | its only job |
|---|---|---|
| **orchestrator** | one CPU process | the manager: picks prompts, sends them to inference, runs the multi-turn loop (tool calls, sandboxes), grades with the rubric, computes advantages, packs batches for the trainer, tells inference when to load new weights |
| **inference pool** | GPUs running vLLM | writes tokens, and records each token's probability (its **logprob**) |
| **trainer** | GPUs running FSDP2 | turns a batch of rollouts plus advantages into new weights |

In INTELLECT-3, 44 nodes did inference and 16 did training (8 H200 GPUs each). Almost three
times as much hardware writes answers as learns from them.

**Why does writing need its own servers?** Writing and learning are different kinds of work.

- **Writing is one token at a time.** To write a 10,000-token answer, the model runs 10,000
  times in a row, each run waiting for the previous token. The paper: "Generating rollouts
  which are many tens of thousands of tokens long quickly becomes a major bottleneck."
- **Learning sees the whole finished answer at once.** The trainer pushes all 10,000 tokens
  through the model in one pass, forwards and backwards, and also holds optimizer state. It
  needs a different memory layout and a different way of splitting the model across GPUs
  (FSDP2, explained after the dry run below).
- **An inference engine has tricks a training framework lacks.** This is general background,
  not from the paper:
  - a **KV cache**: it keeps the intermediate results for tokens already written, so each new
    token costs one small step instead of re-reading the whole answer. vLLM stores this
    cache in fixed-size pages (PagedAttention), so thousands of answers of different
    lengths fit in GPU memory at once;
  - **continuous batching**: many answers share each GPU pass, and when one finishes, a new
    one takes its seat immediately (dry run below);
  - fast kernels, and ways to split one big model across several GPUs.

  The paper puts it in one line: "We rely on vLLM's optimized kernels, parallelism
  strategies, and scheduling for fast rollout generation."
- **The servers speak the OpenAI chat API.** The orchestrator calls them the way our
  `ChatModelPolicy` calls OpenRouter, so any environment that can talk to a chat API works
  unchanged.

**Dry run: continuous batching.** A GPU holds 3 answers at once. Answer A needs 50 tokens,
B needs 2,000, C needs 300.

| after … passes | static batch (wait for all three) | continuous batching |
|---|---|---|
| 50 | A done; its seat sits empty | A done; D takes its seat |
| 300 | C done; its seat sits empty | C done; E takes its seat |
| 2,000 | B done; only now can D, E, F start | B done; D, E and several more are already finished |

With a static batch, A's seat does nothing for 1,950 of the 2,000 passes. Agent rollouts range
from a few hundred to tens of thousands of tokens, so that waste would be the normal case.

**What FSDP2 does on the trainer.** General background, not from the paper. FSDP2 doesn't change
*what* is learned: the loss, the gradients and the update are exactly what one giant GPU would
compute. It changes *where the numbers live*, so a model too big for one GPU can be trained at all.

- **Training needs about 8 times the memory per weight.** Per weight, writing needs the weight
  (2 bytes). Training also needs its gradient and Adam's state (two running averages and a
  full-precision copy): about 16 bytes in the usual setup. INTELLECT-3 has 106B weights, and all
  of them are trained even though only 12B are active per token: about 1.7 TB. One H200 holds 141 GB.
- **Plain data parallel can't start.** It gives every GPU a full copy of everything plus
  different rollouts, then averages the gradients. A 1.7 TB copy doesn't fit on any GPU.
- **FSDP ("fully sharded data parallel") cuts everything into slices.** Weights, gradients and
  optimizer state are split across all GPUs: 16 nodes × 8 = 128 GPUs, so each keeps about
  1/128 (around 13 GB) and has room left for the long answers.
- **A layer is borrowed only while it's used.** To compute a layer, the GPUs pass each other
  their slices of it (all-gather), compute, and drop the borrowed slices. Going backwards, the
  gradients are summed across GPUs and split again (reduce-scatter), so each GPU ends with the
  gradient of its own slice only, and updates only that slice.
- The "2" is PyTorch's rewrite of FSDP (`fully_shard`, one split per weight tensor); the idea
  is the same.

**Dry run: 4 GPUs, one layer of 8 weights.**

| moment | each GPU holds |
|---|---|
| at rest | 2 of the 8 weights, their gradients and their Adam state: a quarter of everything |
| forward | borrows the other 6 weights, runs its own rollouts through the layer, drops them |
| backward | borrows them again, computes gradients for all 8 weights from its rollouts, sums them with the other GPUs and keeps only the sums for its own 2 |
| update | changes its own 2 weights, using the gradient from everyone's rollouts |

Each GPU saw different rollouts, yet all four now hold one updated model, split four ways.
vLLM splits a model differently and keeps no gradients or optimizer state, which is one more
reason the trainer and the inference pool are separate machines.

### 2. Why asynchronous: the trainer and the writers don't wait for each other (Section 2.1.2)

The minutes in these two timelines are made up to keep them simple.

**Synchronous, the simple way.** Write a batch, train on it, write the next batch with the new
weights:

```
time →       0 ──── 10 min     10 ─ 12      12 ──── 22 min     22 ─ 24
inference:   write batch 0     idle         write batch 1      idle
             with θ0                        with θ1
trainer:     idle              train → θ1   idle               train → θ2
```

Two problems:

- Each side idles while the other works.
- A batch is done only when its **slowest** rollout is done. One 200-turn software-engineering
  rollout keeps all 44 inference nodes waiting after the other 4,095 rollouts have finished.

**Asynchronous, the prime-rl way.** Inference keeps writing the next batch while the trainer
learns from the previous one. This is the paper's Figure 3, "one-step off-policy":

```
time →       0 ──── 10 min     10 ──── 20 min       20 ──── 30 min
inference:   write batch 0     write batch 1        write batch 2
             with θ0           with θ0, then θ1     with θ1, then θ2
trainer:     idle              train on batch 0     train on batch 1
                               → θ1                 → θ2
```

Both sides stay busy. The price: batch 1 was written mostly by θ0, but it is used to improve
θ1. The data comes from a slightly **older** model than the one being trained. That is what
**off-policy** means: the policy that made the data is not exactly the policy being updated.

### 3. In-flight weight updates: one rollout, several policies (Section 2.1.3)

Rollouts are long, so prime-rl doesn't wait for them to finish before handing out new weights.
The orchestrator keeps asking the trainer "is there a new version?". When there is, the
inference servers **pause, load the new weights, and continue the same answers** with them.
The paper: "a single trajectory may be generated by multiple policies."

**Dry run: one long rollout.**

| tokens | written by |
|---|---|
| 1 – 4,000 | θ3 |
| 4,001 – 9,000 | θ4 (weights swapped mid-answer) |
| 9,001 – 15,000 | θ5 |
| 15,001 – end | θ6 |

This one rollout was written by **4 policies**.

**The staleness rule.** "We control the maximum off-policyness by discarding rollouts which are
generated by more than `max_off_policy_steps` policies to prevent policy drift." INTELLECT-3
set it to **8**.

| rollout | written by | policies | kept? |
|---|---|---|---|
| R1, a short math answer | θ5 | 1 | yes |
| R2, a medium code answer | θ5, θ6, θ7 | 3 | yes |
| R3, a 200-turn SWE episode | θ2, θ3, … θ11 | 10 | **no, thrown away** |

So a rollout isn't thrown away just for being a step or two old; that is normal and expected.
It is dropped only when it stretched across so many weight updates that its first tokens come
from a model the trainer has long since moved away from. Dropping data also wastes the GPU
time spent writing it, so the limit is generous (8), not 1.

**Why not keep everything?** Because the update is worked out as if the model being trained
had written the rollout itself.

The update says: make the tokens of good rollouts more likely and those of bad rollouts less
likely, for the model we have *now*. That is only right if the rollout came from that model, or
one very close to it. Section 4 measures how close, token by token: the probability the
trainer's model gives the token, divided by the probability the writing model gave it. Near 1
means "this is still something I would write".

**Dry run: one token, `return`, written with probability 0.60.** The trainer is now at θ11.

| written by | θ11 gives it | ratio | what happens (section 4 keeps 0.5 to 5) |
|---|---|---|---|
| θ10, one update ago | 0.55 | 0.92 | used almost at full weight |
| θ3, eight updates ago | 0.05 | 0.08 | masked: teaches nothing |

In a rollout that spans many updates, most tokens end up like the second row. The few that
survive carry the whole update, so it rests on a handful of tokens and points somewhere
different each step: that is "noisy". **Policy drift** is this gap between the model that wrote
the data and the model that learns from it; it grows with every update a rollout spans. Past 8
policies the rollout costs a training pass and adds mostly noise, so it's cheaper to drop it.
Think of coaching from match footage: yesterday's tape shows how you play now, while a tape from
ten versions of you ago mostly shows habits you've already dropped.

### 4. Correcting for old data: masked importance sampling (Section 3.3)

Even the rollouts that are kept are a little off-policy. prime-rl corrects for that token by
token:

1. While writing, the inference server records each token's probability under the policy that
   wrote it: **π_infer**.
2. The trainer recomputes that token's probability under its current weights: **π_train**.
3. **ratio = π_train / π_infer.** A ratio of 1 means they agree. A ratio of 1.5 means the
   current model likes this token 1.5 times as much as the one that wrote it, so the token's
   update is weighted ×1.5. This reweighting is **importance sampling**.
4. If the ratio is outside **[0.5, 5]**, the token's update is set to zero (**masked**), not
   just capped.
5. If any token in a rollout has a ratio below **1e-5**, the **whole rollout** is masked.

**Dry run: four tokens of one rollout.**

| token | π_infer | π_train | ratio | what happens |
|---|---|---|---|---|
| `def` | 0.90 | 0.90 | 1.0 | normal update |
| `merge` | 0.40 | 0.60 | 1.5 | update weighted ×1.5 |
| `(` | 0.50 | 0.10 | 0.2 | below 0.5: masked |
| `slots` | 0.01 | 0.08 | 8.0 | above 5: masked |

Only `def` and `merge` move the weights.

**Why is this needed even with fresh weights?** vLLM and the trainer compute the same model with
different code and numeric precision, so even with identical weights they give slightly
different probabilities. The paper calls this the **trainer-inference mismatch**, found the
two-sided mask "critical" against it, and says the mismatch could crash runs days in.

### 5. Keeping 44 inference nodes busy (Sections 2.1.3 and 2.1.4)

- The orchestrator keeps a large pool of requests in flight. When a **group** (the 16 rollouts
  of one prompt) finishes, its slot gets a new prompt at once. This is continuous batching
  again, one level up.
- Each inference node is an independent server, and the orchestrator holds one client per
  node. Group requests are dealt out **round-robin**. With 3 nodes and 7 groups: node 1 gets
  groups 1, 4, 7; node 2 gets 2, 5; node 3 gets 3, 6.
- They report throughput growing roughly linearly with the number of nodes.

### 6. verifiers: what an environment is (Sections 2.2.1-2.2.2)

An environment is an installable Python module made of four
things: a dataset (prompt plus metadata such as the answer or test cases), a rollout
method (the multi-turn loop that collects tokens and logprobs), a Rubric (one or more
weighted reward functions that see prompt, completion, answer and rollout state), and a
`load_environment` entry point. The class ladder goes Environment → MultiTurnEnv →
ToolEnv → StatefulToolEnv → SandboxEnv → CodeEnv. prime-rl loads environments by their
Python module name, so a new environment needs no trainer code change. Several
environments are mixed into one training run with an EnvGroup, which joins the datasets
and routes each row back to its own environment.

**Dry run: a tiny math environment.**

| part | in the example |
|---|---|
| dataset row | `{"prompt": "What is 2+3?", "answer": "5"}` |
| rollout | one turn: the model replies "The answer is \boxed{5}" |
| rubric | one reward function with weight 1.0: pull out the boxed answer, compare it with `answer`, return 1.0 |
| entry point | `load_environment()` builds the environment from that dataset and rubric and returns it |

prime-rl is started with the module name (say `math_env`). It imports the module, calls
`load_environment()`, and has everything it needs; no trainer code mentions math. With an
**EnvGroup** of `math_env` and `code_env`, the two datasets are joined and each row remembers
where it came from: a math row is graded by the math rubric, a code row runs its tests in a
sandbox, and both land in the same training batch.

### 7. Environments Hub (Section 2.2.3)

Environments are published as standalone packages
with pinned dependencies and a standard entry point, so they can be versioned, shared
and tested apart from any training code. The report says more than 500 environments had
been released on it, helped by an RL Residency and bounty programs.

### 8. Prime Sandboxes (Section 2.3)

Running untrusted model code at RL scale broke the
naive approach: every command went through `kubectl exec`, so every command was a
Kubernetes API request written to etcd, and with thousands of sandboxes the API server and
etcd's write locks pushed each command to about 2.5 s. Their fix: a Rust gateway that
reaches each sandbox pod directly (Kubernetes headless services plus DNS) and a sidecar in
the pod that runs the command with `nsenter`, so the hot path skips the Kubernetes API;
gVisor (`runsc`) for isolation; warm pools and lazy image streaming so a cold start is
under 10 s; and up to 256 sandboxes packed per node.

**Step by step: one `go test` command, before and after.**

| step | naive: `kubectl exec` | Prime Sandboxes |
|---|---|---|
| 1 | the orchestrator asks the Kubernetes API server to run the command in pod P | the orchestrator sends the command to the Rust gateway |
| 2 | the API server writes the request to etcd, Kubernetes' database, which takes a write lock | the gateway finds pod P's address through DNS (a headless service); the API server is not involved |
| 3 | the request is passed on to P's node, then into the pod | the gateway calls the sidecar inside pod P directly |
| 4 | the command runs | the sidecar steps into the sandbox with `nsenter` and runs the command |

With thousands of sandboxes, every command in the naive path queues at steps 1 and 2. That
queue, not the command itself, is what pushed each command to about 2.5 s. The new path never
touches the Kubernetes API, so commands no longer queue behind each other.

#### Deep dive: how the pieces work

Facts from the paper are marked (paper); the rest is general Linux and Kubernetes background.

**A "command"** is anything a rollout runs inside its sandbox: the agent's tool calls (`ls`,
`cat main.py`, `sed -i ...`, `pytest`, `go test ./...`) and the environment's own setup and grading
commands. A 200-turn SWE episode makes about 200 of them. At 2.5 s each that is about 8 minutes of
waiting per rollout, while the inference GPUs wait for tool results.

**A container is a normal Linux process with two kinds of limits.** Namespaces decide what it can
*see*; cgroups decide how much it can *use*.

| namespace | hides |
|---|---|
| pid | other processes |
| mount | the host's files |
| net | network interfaces |
| uts | the hostname |
| ipc, user, cgroup | shared memory, user ids, the resource tree |

Every container on a machine shares **one Linux kernel**. `docker exec`, `kubectl exec` and
`nsenter` all do the same thing underneath: start a process and put it into an existing
container's namespaces.

**Kubernetes in seven pieces.**

| piece | job |
|---|---|
| node | one machine |
| pod | the smallest unit: containers that share a network and, optionally, a process list |
| kubelet | the agent on each node that starts and stops its pods |
| container runtime | creates containers: `runc` normally, `runsc` for gVisor |
| API server | the front desk: every create, delete, status check and exec passes through it |
| etcd | the front desk's ledger, where cluster state is stored |
| Service + CoreDNS | stable names and addresses for pods |

**Why `kubectl exec` broke (paper).** It upgrades an HTTP request to a WebSocket that the API server
proxies to the node's kubelet. Each API operation is persisted in etcd behind write locks, and at
thousands of sandboxes a command took about 2.5 s: "fundamentally unscalable". (Stock Kubernetes
streams an exec rather than storing it, as far as I know; either way every command from every
sandbox queues at one shared front desk.)

**The fix, piece by piece.**

- **Rust gateway (paper):** a small HTTP API, "run this command in sandbox 4711". Kubernetes only
  creates and deletes sandboxes; it never sees individual commands.
- **Headless Service plus a custom CoreDNS (paper):** a normal Service gives a group of pods one
  virtual IP and load-balances across them, useless when a command must reach one exact pod. A
  headless Service (`clusterIP: None`) makes DNS return each pod's own IP. Sandboxes come and go all
  the time, so DNS records churn; hence the high-throughput CoreDNS setup.
- **Privileged sidecar plus `nsenter` (paper):** a second container in each pod, the execution
  agent, runs each command inside the sandbox container's namespaces (demo below).
- **Readiness without the control plane (paper):** the sidecar sends a webhook to the training side
  when it's up, instead of anyone polling pod status through the API server. Kopf (a Python
  framework for Kubernetes operators) handles errors and cleanup.

This is the control plane / data plane split: the API server is the control plane (set things up),
the gateway and sidecars are the data plane (carry every request), like a service mesh's
control plane and its per-pod proxies.

**Demo: the sidecar trick in plain Docker.** Two containers: a target with its own hostname, no
network and a file the agent wrote, and a sidecar that shares only the target's process list
(`--pid=container:...`; in Kubernetes, `shareProcessNamespace: true`).

```bash
docker run -d --name demo-target --hostname sandbox-T --network none golang:1.26-bookworm sleep 300
docker exec demo-target sh -c 'mkdir -p /workspace && echo "the agent wrote this" > /workspace/main.go'
docker run --rm --pid=container:demo-target --privileged golang:1.26-bookworm sh -c '
  hostname; ls /workspace || true
  nsenter --target 1 --uts --mount --net --ipc -- sh -c "hostname; cat /workspace/main.go; ls /sys/class/net"'
docker rm -f demo-target
```

| the sidecar saw | why |
|---|---|
| its own hostname, no `/workspace` | its own uts and mount namespaces |
| the target's `sleep` as PID 1 | the shared process list |
| after `nsenter`: `sandbox-T`, the agent's file, only `lo` | `nsenter` opened `/proc/1/ns/*` and called `setns()` for each, then ran the command inside |

**Why the sidecar must be privileged: tested, not assumed.**

| sidecar started with | result |
|---|---|
| no extra powers | `reassociate to namespace 'ns/uts' failed: Operation not permitted` |
| only `--cap-add SYS_ADMIN` | works |
| `--privileged` | works |

Joining another process's namespaces with `setns()` needs the `CAP_SYS_ADMIN` capability, which
Docker and Kubernetes drop by default (it also allows mounting filesystems). The catch: a command
started through `nsenter` **inherits the sidecar's powers**. In the test, the target's own process
had Docker's usual 11 capabilities, the command run through `nsenter` had all 41 as root, and after
`setpriv --reuid=65534 --regid=65534 --clear-groups --inh-caps=-all --bounding-set=-all` it had 0
as `nobody`. So a careful sidecar drops its powers before running model code.

**gVisor (paper: the runtime is gVisor; details from gVisor's docs).** The Sentry is a kernel
written in Go that runs in user space and reimplements Linux's system calls, memory, filesystems,
networking, processes and namespaces; a Gofer helper does the file access. System calls are caught
with seccomp ("systrap", the default) or KVM, and gVisor says it "never passes through any system
call to the host". A pod's containers run in one gVisor sandbox, and gVisor lists `setns` as fully
supported, so the sidecar's `nsenter` is handled by the Sentry and the host kernel never sees it.
That is probably what makes a privileged sidecar acceptable: its powers are checked by the Sentry,
so a command that inherits them can still only reach the host by breaking gVisor first (my reading;
neither source says what `privileged: true` becomes under gVisor).

| runtime | isolation | cost |
|---|---|---|
| runc | namespaces; shares the host kernel | fastest, weakest |
| gVisor | a user-space kernel between the program and the host | slower system-call-heavy work (compiling, file I/O); strong |
| microVM (Firecracker, Kata) | a separate guest kernel on a hypervisor | heaviest start and memory; strongest |

**Cold starts (paper).** A private registry streams images: a sandbox starts once the chunks its
entrypoint needs have arrived, and the rest streams in the background, so any image cold-starts in
under 10 s. Warm pools keep sandboxes for standard images already running, so acquiring one is
effectively instant.

**256 sandboxes per node and QoS (paper: custom autoscaler, bin-packing scheduler, Burstable QoS).**
Each container in Kubernetes can set two numbers per resource: a **request** (the guaranteed floor
the scheduler reserves) and a **limit** (the hard ceiling). The QoS class follows from them:

| class | set how | under pressure |
|---|---|---|
| Guaranteed | request = limit, for CPU and memory | never squeezed below its share; evicted last |
| Burstable | a request below the limit | gets its floor, may use more when the node has spare; evicted before Guaranteed if over its request |
| BestEffort | nothing set | uses leftovers; evicted first |

CPU over the limit is throttled (slowed); memory over the limit is killed. Burstable fits
sandboxes: most of the time they wait for the model, so small requests let 256 fit by the
scheduler's arithmetic, and the limit lets a busy one compile quickly. Made-up example: on a
64-CPU node, 256 sandboxes requesting 0.25 CPU each fill the node exactly; with a limit of 2 CPUs
each, all of them compiling at once would want 512 CPUs and everyone slows down. That is the
infra-noise risk, the same lesson as our `vf-validate` run (0/15 with every task at once, 15/15 two
at a time). regress's Docker sandbox is the Docker version of Burstable: `--memory-reservation 512m`
is the floor, `--memory 2g` the ceiling.

**Compared with regress.**

| | regress | Prime Sandboxes |
|---|---|---|
| lifetime | one container per episode for the agent's test runs (`EpisodeContainer`), a fresh one per grade | one long-lived pod per rollout |
| what runs inside | `go test` only; file reads and writes happen on the host folder | every command |
| isolation | runc plus hardening: no network, read-only root, `cap-drop ALL`, `no-new-privileges`, user `nobody`, memory, CPU and process limits | gVisor plus network policies |
| command path | docker CLI → Docker daemon → `docker exec` | gateway → sidecar → `nsenter` |
| scale | one machine | thousands of sandboxes |

Keeping one container per episode cut a visible-test run on `lru_cache` from a median 0.96 s to
0.39 s on Docker Desktop; grading still gets its own fresh container, so the hidden tests never
enter the container the agent's code ran in.

### 9. Compute (Section 2.4)

512 H200 GPUs over 64 nodes, InfiniBand, Slurm. The RL run used
60 nodes: 16 for training and 44 for inference.

### 10. Training recipe (Section 3)

Two SFT stages (general reasoning, then agentic data
with longer context), then RL. The RL mix (Section 3.1):

| environment | size | how it is graded |
|---|---|---|
| math | 21.2K problems | `math-verify`, with an LLM judge to re-check rule-based misses |
| code | 8.6K problems | up to 15 test cases run in Prime Sandboxes (over 4,000 concurrent) |
| science | 29.3K problems | `math-verify` plus an LLM judge |
| logic | 11.6K problems, 29 task types | rule checkers (puzzles such as Sudoku, Minesweeper) |
| deep research | 2.2K for RL | 1 for a correct final answer, else 0 |
| software engineering | over 20,000 sandbox images | the repo's tests must go from failing to passing; up to 200 turns |

Two details matter for us: each dataset was **filtered by difficulty** using a small
model's solve rate over 8 or 16 tries (tasks that are always solved are dropped), and when a
**sandbox fails, the rollout is masked out** instead of being scored 0. RL ran with 256
prompts × 16 rollouts per step, a 65,536-token context, and about 1,500 s per step.

**Dry run: the difficulty filter.** Before training, each math problem was tried 8 times by a
small model (Qwen3-4B-Thinking):

| problem | small-model solves | decision |
|---|---|---|
| A | 8/8 | too easy: dropped (our "always solved" bucket) |
| B | 5/8 | kept |
| C | 0/8 | kept: the report only says it dropped problems that were too easy, and the big model may still solve C |

During training the same idea runs online. Problems sit in easy, normal and hard pools by
their observed solve rate, a problem whose pass rate reaches 1 is not drawn again, and groups
where every rollout got the same reward are discarded (their advantages are all 0, as in the
first dry run).

**Dry run: mask or score 0?** A group of 4 rollouts for one code prompt. Rollout 4's sandbox
crashed before its tests ran. The report doesn't say whether a masked rollout still counts in
its group's average; this example assumes it doesn't.

| rollout | what happened | if the crash is scored 0 (mean 0.5) | if the crash is masked (mean of 3 = 0.67) |
|---|---|---|---|
| 1 | tests pass (1) | +0.5 | +0.33 |
| 2 | tests pass (1) | +0.5 | +0.33 |
| 3 | tests fail (0) | −0.5 | −0.67 |
| 4 | sandbox crashed | −0.5: the model is punished for our crash | no update at all |

Scoring the crash 0 teaches the model to avoid whatever it did in rollout 4, which may have
been fine. It also makes the failing rollout 3 look less bad (−0.5 instead of −0.67). This is
the rule our Day 4 sandbox follows: infra errors are dropped, not failed.

## Results that matter

Table 2 (Section 4):

| model | AIME24 | AIME25 | LiveCodeBench v6 | GPQA | HLE | MMLU-Pro |
|---|---|---|---|---|---|---|
| INTELLECT-3 | 90.8 | 88.0 | 69.3 | 74.4 | 14.6 | 81.9 |
| GLM-4.5-Air (Z.ai's own post-training of the same base) | 84.6 | 82.0 | 61.5 | 73.3 | 13.3 | 73.9 |
| GLM-4.6 (larger) | 92.0 | 90.3 | 73.0 | 78.8 | 13.3 | 83.1 |
| DeepSeek v3.2 | 88.1 | 84.7 | 71.6 | 81.4 | 17.9 | 84.6 |

- Biggest gains over GLM-4.5-Air are on math and code (+6.2 AIME24, +7.8 LiveCodeBench), the
  domains with code-checkable rewards. Science (GPQA) moved by about 1 point.
- Rewards and benchmark scores were still going up when RL stopped, so the run had not plateaued.

## What went wrong later

- **The entry point changed.** The paper describes a `load_environment()` function returning
  an Environment with a Rubric. verifiers v1 (the 0.2+ releases) dropped that API: an
  environment is now a package whose `__all__` exports a `Taskset`, tasks carry their own
  `@vf.reward` methods, and harnesses (bash, Codex, ...) are separate from tasks. The Hub
  CLI now tags each push as v0 or v1. Our environment is v1, so the paper's class ladder
  is history for us.
- **Two repos, not one.** The community environments repo (first `prime-environments`, now
  `community-environments`) still uses the old API; Prime Intellect's own v1 environments
  moved to a separate `prime-envs` repo that is maintained by their team.
- **Benchmarks are self-run.** Some comparison numbers come from OpenRouter or TogetherAI
  runs and AIME is graded without an LLM judge, so the table is not a controlled comparison.
- **Masking hides infra failures from the reward, but not from you.** Dropping failed-sandbox
  rollouts keeps the reward clean, but if failures cluster on hard tasks, the training
  mix quietly shifts toward easy ones. The report does not say how often it happened.

## The lesson in one line

**An environment is worth what a trainer can do with it without asking you: make it
installable by name, graded by code, honest about infra failures, and filtered to tasks
that are neither always nor never solved.**

## Where this shows up in our code

| INTELLECT-3 idea | here |
|---|---|
| environment = installable module a trainer loads by name | [`environments/regress/`](../environments/regress/) (v1: `__all__` exports `RegressTaskset`) |
| publish with pinned dependencies | [`environments/regress/pyproject.toml`](../environments/regress/pyproject.toml) pins `regress` to a commit, so a Hub install gets the audited grader (Day 8) |
| failed sandbox → mask, never score 0 | `hidden_tests_pass` raises `vf.SandboxError` on infra problems ([`taskset.py`](../environments/regress/regress_env/taskset.py)); Day 4 split infra errors from task failures |
| SWE reward = tests go from failing to passing | hidden `fail_to_pass` tests in [`grader/grade.py`](../regress/grader/grade.py) |
| difficulty filter by solve rate | difficulty buckets in [`baselines/`](../regress/baselines/) (Day 7) |
| sandboxes at scale | our Docker sandbox (Day 4) and the `-c 2` concurrency finding in the [environment README](../environments/regress/README.md) |
| the publish step | [`PUBLISHING.md`](../environments/regress/PUBLISHING.md): the drafted PR and `prime env push` command |

## Check yourself

1. Name the four parts of a verifiers environment as the paper describes them, and say what replaced `load_environment` in verifiers v1.
2. prime-rl lets inference run on old weights. What setting stops a rollout from being too stale, and what value did INTELLECT-3 use?
3. When a code or SWE sandbox fails, INTELLECT-3 masks the rollout. Why is that better than giving it reward 0, and what could it still hide?
4. Why did the naive `kubectl exec` setup reach about 2.5 s per command, and name two things Prime Sandboxes did about it.
5. INTELLECT-3 filtered tasks by a small model's solve rate. Which of our Day 7 difficulty buckets would that filter throw away, and why?
6. Why do 44 nodes write answers and only 16 train? Name two things vLLM does that a training framework doesn't.
7. A 300-token math answer and a 40,000-token SWE episode start at the same moment. Which is more likely to be thrown away by `max_off_policy_steps`, and why?
8. A token was written with probability 0.2 and the trainer now gives it 0.05. What is the ratio, and does the token change the weights?
