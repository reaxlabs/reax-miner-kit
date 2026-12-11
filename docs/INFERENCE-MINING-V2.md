# Inference mining v2

**Rules version 1.3.1** (rule 5 explains how the network-wide emission rules handle unpaid pot balances after the transition. Direct pay and caps still apply). **Version 1.3, 7 December 2026** (rule 10: operators are solely responsible for every licence their setup requires, including NVIDIA's; we do not verify licences). **Version 1.2 was announced in #92 on 30 November 2026 at 16:23 UTC.** The pioneer bonus is included in the final 50 % payout cap for each operator in each model pot. The 50 % payout cap applies since paid mining v2 opened on 4 December 2026 at 14:00 UTC. Read [the rules in full](#the-rules-in-full-binding-text) and the [paid start update](#paid-start-update).

## Paid start update

The paid opening will be announced in #92 at least 24 hours ahead. Keep your current setup until the opening is confirmed.
The existing pools continue at their current rates until the paid opening. Their seven-day transition starts at the
actual opening. See the [live mining rules](https://reax.co/mining/v2/) for the current status.

## What you mine

You serve one of the decision models on our list (see [Model list](#model-list-v1-pots)) on your own GPU or CPU, with the
exact pinned weights and runtime from the miner kit. Validators send your node secret test questions and load probes, and
later real customer requests. You are paid for verified serving capacity in that model.

- **Every listed model has its own pot.** Pick a model your hardware fits; you earn from that model's pot.
- **Today's four pools (s1-fast, s1-lite, s1-cpu, global s1-pro) end** 7 days after the start. Switching to a pot model is
  one command.
- **Anyone can join a global pot.** No seat, application or permission is needed. Register a hotkey and serve.
- **EU operators** are a separate, contracted layer for customers whose data must stay in the EU (see Global pots and the EU layer).

## How you are paid

1. **45 % of all miner emissions** of subnet 92 go to inference mining.
2. That 45 % is split into **one pot per listed model**. Bigger models get bigger pots, by the GPU class the model needs:

   | GPU class | Weight |
   |---|---|
   | 96 GB | 1.0 |
   | 48 GB | 0.6 |
   | 24 GB | 0.35 |
   | 16 GB | 0.15 |
   | CPU | 0.03 |

   A pot's budget = 45 % x its weight / the total pot weight in the active validator configuration (currently 7.63; includes the retired elephant-1 slot until the next validator release updates it to 7.28).
3. **Inside a pot you are paid by your share of the verified capacity** in that model: your capacity / all operators'
   capacity in the pot. Capacity is measured as today: secret reference answers, surprise load probes that hit all hotkeys
   of the pot at the same moment, and a strike resets you to zero. In global pots an answer must match the pinned reference
   exactly.
4. **Base pay = pot budget x your share, limited by your base cap.** Total pay, including the pioneer bonus, is capped at 50 % of each pot per operator.

Any pot budget left after base pay and eligible pioneer bonuses is not paid to the pot's operators. During the first seven days, available balances may fund the legacy transition up to its limit. After the transition, any unpaid pot balance is handled by the network-wide emission rules. It does not increase direct pay from an individual model pot. Rewards are variable subnet emissions and can be zero. Nothing already earned is taken away.

## Pots and caps

- **Operator** = everything that shares a coldkey, a /24 network or a multi-node gateway. Several hotkeys or coldkeys on
  one /24 are one operator.
- **One operator gets at most 50 % of a pot, including the pioneer bonus and across all linked hotkeys.** This leaves room for independent operators to earn from the same pot.
- **Base pay reaches the full 50 % cap only at one full GPU unit or more.** A full unit means one GPU of the model's class running at reference speed in our probes. At 0.4 units, base pay is capped at 20 % of the pot.
- **The cap is per pot.** One operator can hold up to 50 % in each pot it serves.
- **Pioneer bonus.** On a newly listed model (or one that had no operator for 7 days), the 1st, 2nd and 3rd operator that
  qualifies with at least one full unit gets +50 %, +25 % and +12.5 % on its pay. Each bonus falls in a straight line to 0
  within 48 hours of that operator's own qualification. The extra payment is limited by the unpaid pot budget and the room under the operator's 50 % total ceiling. If the unpaid balance cannot cover all eligible extras, they shrink proportionally. Base payments are preserved. Once per coldkey per model; at most one bonus round per model every 30 days.

## Illustrative pot budgets

In the current validator release, configured global pot weights add up to **7.63** (11 active global models — six 96 GB, one 48 GB, one 24 GB, two
16 GB, one CPU = 7.28 — plus the retired elephant-1 24 GB slot of 0.35 until the next validator release updates the denominator to 7.28; mammoth-1 is EU-only and not counted). The examples below show budgets per 1,000 alpha of miner
emissions, before the cap, the pioneer bonus and any EU-layer pay. Pay starts only after the reference checks and the confirmed launch.

| Pot | Budget per 1,000 alpha of miner emissions | Share of all miner emissions |
|---|---|---|
| d3, Karpo Decision 31B, Clef 27B (96 GB, each) | 450 x 1.0 / 7.63 = **59.0** | 5.90 % |
| Blink v0.3 (48 GB) | 450 x 0.6 / 7.63 = **35.4** | 3.54 % |
| Torchcast Decision 4B (16 GB) | 450 x 0.15 / 7.63 = **8.8** | 0.88 % |

A listed pot that has not opened keeps its budget unpaid. Rule 5 governs that balance. Each open pot retains its
assigned budget. The worked examples below use the same 7.63.

## Worked examples (in alpha, not prices)

All examples count **alpha per 1,000 alpha of miner emissions**: whatever the subnet emits to miners, 450 of every 1,000
go to the inference pots. In the current validator release, configured pot weights total 7.63 (by hardware class: 1.0 for
96 GB, 0.6 for 48 GB, 0.35 for 24 GB, 0.15 for 16 GB, 0.03 for CPU; includes the retired elephant-1 slot until the next validator release updates it to 7.28) and no EU-layer pay. EU-layer pay comes out of the same 45 % and
makes every pot slightly smaller.

| Pot | Budget per 1,000 alpha of miner emissions |
|---|---|
| a 96 GB model (e.g. d3) | 450 x 1.0 / 7.63 = **59.0** |
| the 48 GB model (Blink) | 450 x 0.6 / 7.63 = **35.4** |
| a 24 GB model (e.g. Clef Flash) | 450 x 0.35 / 7.63 = **20.6** |
| a 16 GB model (e.g. Kev 4B) | 450 x 0.15 / 7.63 = **8.8** |
| the CPU model (Laya) | 450 x 0.03 / 7.63 = **1.8** |

**Example A, two operators and the cap.** In the d3 pot (59.0), operator A has 3 full units and operator B has 1.
A's share is 75 %, capped at 50 %: **29.5**. B's share is 25 %: **14.7**. The remaining 14.7 is not paid to A or B. In the first seven days it may fund today's pools up to their transition limit; after that it is handled by the network-wide emission rules. If a third operator C joins with 2 units, the shares become A 50 %,
B 16.7 %, C 33.3 %: A **29.5**, B **9.8**, C **19.7**, and nothing is left unpaid.

**Example B, a small node alone.** Operator D is alone in a 24 GB model pot (20.6) with a slow GPU worth 0.4 units. Its base cap is 0.4 x 50 % = 20 %: **4.1**. It needs one full unit to qualify for pioneer eligibility.

**Example C, pioneer bonus.** A lone pioneer with one full unit has 50 % base pay, already reaching the total cap, so receives no bonus: total pay stays **50 % at qualification, after 24 hours and after 48 hours**. With 30 % base pay, a first pioneer can receive **45 %, 37.5 % and 30 %** at those times, assuming unchanged base pay and enough unpaid pot budget. All percentages are shares of that model's pot.

**Example D, TEE bonus (once it is live).** Three operators with 2 full units each serve the Karpo pot (59.0). F runs a
verified TEE node, so its 2 units count as 3. Shares: F 3/7 = 42.9 %, G and H 2/7 = 28.6 % each: F **25.3**, G and H
**16.9** each. Without the TEE each would get a third: **19.7**.

## TEE: what, why, how to join

- **What.** A TEE node is a confidential VM with a confidential-computing GPU. The CPU (AMD SEV-SNP or Intel TDX) and the
  GPU (NVIDIA, confidential computing on) prove by attestation which software runs and that nobody, including the host,
  can read the requests. Our verifier checks this about every hour; a verdict is valid for 6 hours.
- **Why.** Customers send private business decisions. With a TEE we can show them that a miner cannot read their data.
  That is what lets us send more real customer traffic to miners.
- **What it earns.** GPU-hours with a valid TEE verdict count **1.5x** toward your pot share, from the moment validators
  send scored pot traffic to the attested node itself. We confirm that start in #92; there is no date until then.
- **Current Global status.** TEE stays optional on 3 December because none of the listed models meets the threshold of two
  independent operators, each with a valid TEE verdict and at least one full GPU unit in that model’s open Global pot. The
  next coverage check is 7 December. See the [30 November #92 outcome](https://discord.com/channels/799672011265015819/1551633427038736454/1576997339707736259).
- **Hardware.** RTX PRO 6000 Blackwell Server Edition, H100, H200 or B200 with confidential computing on. Proven end to end:
  AMD SEV-SNP (EPYC Turin) with RTX PRO 6000 on a Verda confidential VM.
- **Licences.** Operators are solely responsible for holding every licence their setup requires, including NVIDIA's licence terms for confidential computing in commercial use. By serving on a TEE pot or the EU layer you confirm that you comply. We do not verify licences and do not ask for proof.
- **How to join (about 15 minutes for the T1 level).** Rent a confidential VM, install the node stack and the attestation
  agent from the kit's `tee/` folder with your hotkey, then say in #92 that your node is ready; we tell you how to register
  it privately. There is no onboarding limit; nodes are registered in the order they arrive. Step by step:
  [TEE-OPERATOR.md](TEE-OPERATOR.md).

## Global pots and the EU layer

| | Global pots | EU layer |
|---|---|---|
| Who | anyone, permissionless | operators under contract (operator agreement) |
| Where | anywhere; a global TEE node needs **no** EU site | EU sites only; data stays in the EU |
| TEE | optional on 3 Dec; next coverage check 7 Dec; 1.5× after scored traffic reaches attested pot nodes and the start is confirmed in #92 | required, except for operators individually approved by Florian during the transition (rule 8) |
| Answer check | answers must match the pinned reference exactly | our answer test (answer quality instead of bit-identical answers), so as many parallel requests as the hardware answers correctly |
| Pay | share of the model's pot (see How you are paid) | per verified GPU-hour at the rate set by the operator agreement |
| Bonuses | pioneer bonus, TEE 1.5x | contracted hourly rate only |

A GPU, host, IP or hotkey cannot be in both layers. EU interest: ask in #92 and we route you to the operator agreement.

## Timeline and checks

| When | What happens |
|---|---|
| Now | The four existing pools continue at their current rates. Keep using the current miner kit. |
| Start (announced at least 24 hours ahead). See the [paid start update](#paid-start-update). | Pots open for models with passed reference checks and a released miner configuration. More models join after both checks. |
| First 7 days after the start | Today's pools are paid only what the pots do not pay out, never more than today. Then they end. |
| Once validators send scored pot traffic to attested nodes (confirmed in #92) | TEE units count 1.5x. |
| Global TEE status | TEE stays optional on 3 December because none of the listed models meets the threshold of two independent operators, each with a valid verdict and at least one full unit in that model’s open Global pot. See the [#92 outcome](https://discord.com/channels/799672011265015819/1551633427038736454/1576997339707736259). |
| Next coverage check | 7 December; the result will be posted in #92. |
| Any time | New models can be added without notice. Removing a model is announced at least 24 hours ahead, and its pot pays during that time. |

## Questions miners asked

- **When should I switch, and which models will be open?** The paid opening will be announced in #92 at least 24 hours
  ahead. Keep your current setup until the opening is confirmed. Check the start update for your model and the released
  `reaxctl models` catalogue before switching. A model opens once the paid release is active, its reference check passes
  and the corresponding miner release is available. Use `reaxctl switch --model <id>` to change models. The kit rolls
  back if the new model fails its self-check. The four existing pools enter a seven-day transition from the actual paid
  opening.
- **How soon after I start does a new slot earn?** Not from its first answer. Validators send a round about every
  2 minutes and check 3 of your answers per round against the reference. Your score is a running average in which each
  checked round counts 10 %, and a pot pays only from a score of 0.3. From zero that takes 4 passing rounds in a row
  (5 if your answers are slow), so about 10 minutes of answering. Your capacity counts once a surprise load probe on your
  slot has been checked. The checks are not instant: the first 40 checked answers of a new slot (about 13 rounds) go
  into a priority lane and are checked as soon as the reference reaches them; later answers wait for the next four-hour
  boundary (00, 04, 08, 12, 16 or 20 UTC). Payouts are then set about every 72 minutes (360 blocks). So plan for the
  first payout in a new pot to arrive a few hours after you start, not minutes: if you start at 14:00 UTC, the next
  four-hour boundary is 16:00 UTC and the next payout setting follows within about 72 minutes. Each round your slot
  misses lowers its score by 10 % of its current value, so keep it answering.
- **What should I do before the first probes?** Let the model finish loading and warm up before your miner answers
  validators. A slot that has never been measured can be probed in the next round it answers, and a probe counts only
  what your server actually answers in that window, so a cold server shows little or no capacity until a later probe
  (probes run about every 20 minutes). If you start the runtime yourself, send it a few requests first.
- **Do I need a seat or approval for a global pot?** No. Global pots are permissionless. Only the EU layer needs an
  agreement.
- **Can I test a pot model before the start?** The kit is out now, but pot models appear in `reaxctl models` (and in
  `reaxctl selfcheck`) only with the release that starts the pots. Until then the kit serves today's pools.
- **Can one hotkey serve several pot models?** One model per hotkey per machine is the supported path; the starting release
  confirms whether one hotkey can hold several pot models.
- **I run two machines with different coldkeys on different networks. One operator or two?** Two, if they share no coldkey,
  no /24 network and no multi-node gateway. Both are probed at the same moment, so if they share one backend each shows only
  part of the capacity.
- **Several coldkeys on one /24?** One operator: one 50 % cap and one pioneer place per model. The cap is per pot, so serving
  different models from one /24 is fine.
- **Can one GPU serve several pots?** Allowed, but no gain. Each pot measures capacity in its own model, so a split GPU shows
  only part of its capacity in each, and the full cap needs one full unit per pot.
- **Do the pot budgets count only listed pots? Does an empty pot raise the others?** Budgets are divided by the total pot weight in the active
  validator configuration (currently 7.63, which still includes the retired elephant-1 slot until the next validator release updates it to 7.28). A pot that has not opened or has no qualified operator does not raise the others.
- **How does the 50 % limit work across hotkeys?** At paid opening, Rule 1.2 limits one operator to 50 % of each model's pot in total, including any pioneer bonus. Hotkeys linked by a shared coldkey, /24 network or multi-node gateway count together. A full GPU unit means one GPU of the model's class running at reference speed in our probes. Below one full unit, the base-pay limit scales with verified capacity; for example, 0.4 units can earn up to 20 % in base pay. The total cap still applies.
- **Does an early TEE verification start my pioneer bonus or reserve a place?** No, they are separate. The pioneer clock
  starts when you qualify in a model's pot with a full unit. A TEE verdict only means your node counts as TEE once the TEE
  bonus is live. A node can earn both.
- **Is one RTX PRO 6000 Server Edition a full unit?** It is a 96 GB-class GPU. Whether it is a full unit is measured: if it
  reaches reference speed in our probes, yes; if slower, its cap shrinks in proportion.
- **Does a global TEE node have to be in the EU?** No. Only the EU layer requires EU sites.
- **When does the pioneer bonus start?** For a newly listed model, or one with no operator for seven days, the first
  three operators to qualify with at least one full unit can earn starting bonuses of 50 %, 25 % and 12.5 % of their base
  pay. Each bonus falls linearly to zero over 48 hours from that operator’s qualification. It uses the unpaid pot balance
  and room under the operator’s 50 % total cap; if the balance cannot cover all eligible bonuses, they shrink proportionally.
  Base pay is preserved.
- **How does TEE affect Global and EU rewards?** In Global pots, verified GPU-hours with a valid TEE verdict count 1.5×
  toward an operator’s pot share once validators send scored pot traffic to the attested node and confirm the start in #92.
  The operator cap still applies. Global TEE coverage requires at least two independent operators per listed model, each
  with a valid verdict and at least one full unit in that model’s open Global pot. EU operators are paid per verified
  GPU-hour; the operator agreement sets the rate, same-class Global reference where applicable, and any floor and ceiling.
  EU operators need an approved EU deployment. TEE deployments need a valid verdict. Rule 8 describes the
  case-by-case exception. The answer test sets the concurrency their configuration can serve. See the [latest Global TEE result](https://discord.com/channels/799672011265015819/1551633427038736454/1576997339707736259).
- **What is the Global TEE status on 3 December?** TEE stays optional because none of the listed models meets the
  threshold of two independent operators, each with a valid TEE verdict and at least one full GPU unit in that model’s open
  Global pot. The next coverage check is 7 December. The separate 1.5× multiplier starts only after validators send scored
  traffic to attested pot nodes and we confirm the start in #92. Read the [30 November outcome](https://discord.com/channels/799672011265015819/1551633427038736454/1576997339707736259).
- **Is there a limit on TEE onboarding?** No fixed limit; nodes are registered in the order they arrive.
- **Where is the TEE scored?** Inside the confidential VM, through the endpoint your hotkey commits on chain. WireGuard to
  our gateway is only needed for EU-layer serving.

## The rules in full (binding text)
1. **One pot per listed model.** The inference part of miner emissions rises to **45 %**. It is split into one pot per listed model, weighted by the GPU class the model needs
   (96 GB 1.0, 48 GB 0.6, 24 GB 0.35, 16 GB 0.15, CPU 0.03). Later the weights may also follow customer demand per model;
   any such change is announced before it applies.
2. **Pay follows verified capacity in that model.** Same checks as today: secret reference answers, simultaneous capacity
   probes across all hotkeys of the pot, and a strike resets you to zero. Global pots keep the strict check: answers must
   match the pinned reference exactly.
3. **At most 50 % of a pot per operator, including any pioneer bonus.** An operator is everything that shares a coldkey, a /24 network or a multi-node gateway. Below one full unit (one GPU of the model's class at reference speed), the base-pay cap shrinks in proportion.
4. **Pioneer bonus.** On a newly listed model (or one with no operator for 7 days), the 1st, 2nd and 3rd operator that
   qualify with at least one full unit get +50 %, +25 % and +12.5 % on their pay. Each bonus falls linearly to 0 within 48 h
   of that operator's own qualification. Each extra payment is limited to the headroom below the 50 % total cap, with all extras funded from the pot's unpaid budget. If needed, eligible extras shrink proportionally to fit that budget. Base payments stay fixed. Once per coldkey per model; at most one bonus round per model per 30 days.
5. **No extra direct pay from unpaid pot balance.** Pot budget remaining after base pay and eligible pioneer bonuses is not paid to the pot's operators. During the first seven days, available balances may fund the legacy transition up to its limit (rule 7). After the transition, any unpaid pot balance is handled by the network-wide emission rules. It does not increase direct pay from an individual model pot. There is no limit on operators per pot.
6. **The list.** Models come from the top of the decision leaderboards (Hugging Face Decision Index, Artificial Analysis
   Decision Index, JevBench open-weights capability and composite), the models customers use on decisionmodels.io, and our
   own REAX model, all with a licence that allows commercial serving. Adding a model needs no notice. Removing a model is
   announced at least 24 hours ahead, and its pot keeps paying during that time.
7. **Transition for today's pools.** From the start, s1-fast, s1-lite, s1-cpu and the global s1-pro pool are paid only what
   the new pots do not yet pay out (never more than today), for 7 days. Then they end. Switching a miner to a pot model is one
   command (`reaxctl switch --model <id>`).
8. **EU operators** (under contract, data stays in the EU) are a separate layer. Operators must run in a TEE:
   confidential computing with attestation that our validators check. During the transition, Florian may individually
   approve vetted, reputable, large-scale EU operators he knows well to run without TEE if they meet the applicable data
   protection and security standards. They are admitted by our answer test instead of bit-identical answers, so they
   can run as many parallel requests as their hardware answers correctly. They are paid per verified GPU-hour, with attestation required for TEE deployments.
   The operator agreement sets the rate, the same-class Global reference where applicable, and any floor and ceiling. A
   GPU, host or IP cannot be in both layers.
9. **Start.** The validator release with the pots starts at a time announced in #92 at least 24 hours ahead. See the
   [paid start update](#paid-start-update). A model opens once the paid release is active, its reference check passes
   and the corresponding miner release is available.
10. **Transition toward TEE for all inference mining.** Global TEE stays optional on 3 December because none of the listed models meets
    the threshold of two independent operators, each with a valid TEE verdict and at least one full GPU unit in that model’s open Global pot. The next coverage check is 7 December; see the [30 November #92 outcome](https://discord.com/channels/799672011265015819/1551633427038736454/1576997339707736259).
    GPU-hours with a valid TEE attestation count 1.5x toward your pot share only after validators send scored pot traffic
    to the attested node itself and we confirm the start in #92. Global TEE nodes have no EU location requirement; only
    the EU layer (rule 8) requires EU sites. A TEE operator counts for a pot when it has a valid verdict and at least one
    full GPU unit in that pot. There is no fixed onboarding limit; nodes are registered in the order they arrive.
    TEE-capable GPUs: RTX PRO 6000 Server Edition, H100, H200 or B200 with confidential computing on. Operators are solely responsible for holding every licence their setup requires, including NVIDIA's licence terms for confidential computing in commercial use. By serving on a TEE pot or the EU layer you confirm that you comply. We do not verify licences and do not ask for proof.
    Setup notes for TEE nodes: [TEE-OPERATOR.md](TEE-OPERATOR.md).
    See rule 8 for individually approved EU exceptions during the transition.



## Model list v1 (pots)
| Model | GPU class | At start? |
|---|---|---|
| d3 (vllm-sr/d3) | 96 GB | subject to launch checks |
| Karpo Decision 31B | 96 GB | subject to launch checks |
| Clef 27B (Cloudflare/clef) | 96 GB | subject to launch checks |
| Blink v0.3 NVFP4 | 48 GB, Blackwell only | subject to launch checks |
| Torchcast Decision 4B | 16 GB | subject to launch checks |
| Kev 4B (no batching, one at a time) | 16 GB | joins when its check passes |
| Laya 421M | CPU (or GPU in fp32) | joins when its check passes |
| Torchcast Decision 31B (no batching, one at a time) | 96 GB | joins when its check passes |
| Perplexity Decider v1.3 | 96 GB | joins when its check passes |
| Clef Flash | 24 GB | joins when its check passes |
| AutoTrust Decider Pro 35B | 96 GB | joins when its check passes |
| mammoth-1 | 96 GB | EU operators only |

REAX 1.3 is outside the v2 pots for now, and elephant-1 has been withdrawn from the announced list. A model opens after its reference check passes and a listing decision is made. See the [live mining rules](https://reax.co/mining/v2/) for the current launch status.

## How to start
```sh
curl -fsSL https://raw.githubusercontent.com/reaxlabs/reax-miner-kit/v0.2.4/install.sh \
  | bash -s -- --model <model id> --commit <commit announced at https://reax.dev/mine/>
./reaxctl models                     # every model, what it needs, whether this machine fits
./reaxctl switch --model <model id>  # move to another model; rolls back if the new model fails its check
```
`reaxctl models` shows which models the current kit can install. The kit can list a model before its pot opens for rewards. Check the [live mining rules](https://reax.co/mining/v2/) for the opening status.

The [current release descriptor](../releases/current.json) supplies the runtime, weight and manifest pins for installable models. Use `./reaxctl models --status coming` to see models awaiting an installable release.
