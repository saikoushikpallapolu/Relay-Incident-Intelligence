# Recovery under changing load

Relay uses the quota recovery case to show why clearing a queue quickly is only one part of safe recovery. It runs the same frozen backlog and 300-second replay window for every candidate. A deliberately faster pacing option may pass at observed load and then exceed worker capacity during a dip.

## Required checks

The study uses observed load, a burst of arrivals, a dip in worker capacity, and both changes together. Except for observed load, a disturbance affects the first 60 seconds, or the entire window if shorter. The burst adds 25% of observed spare throughput to arrivals. The dip takes away 18% of observed spare throughput, with a minimum loss of one record per second. These are policy-selected synthetic scenarios. They do not estimate the chance of production failures.

A candidate can be recommended only if it passed the existing evidence and safety checks and all four required replays. The replays check backlog clearance, worker headroom, conservation, and retry pressure. If the required results are incomplete, the study withholds approval. A faster simulated recovery cannot override a failure.

## How ranking works

For each required scenario, Relay finds the fastest passing clearance among options that passed independent verification before the study. A candidate's regret is its additional clearance time relative to that reference. Relay ranks survivors by the largest of those differences, in seconds. A smaller worst-case difference gets priority. The package shows the reference times and how many candidates survived. When exactly one option survives, safety checks made the choice and the score describes its trade-off.

Relay also searches for a capacity-loss boundary. It starts with a 30% worker-capacity loss during the first minute. If that fails, it tests the midpoint between the largest passing loss and the smallest failing loss seen so far. It allows up to five probes per tested candidate and uses the planning deadline. The report shows the smallest **tested** loss that failed. This search is exploratory and does not widen the approval envelope. It uses neither a probability model nor reinforcement learning.

## Try the normal workflow

Open the workspace, choose **Snapshot lab**, and run **Provider quota cut**. Open **Remediation** and find **What if conditions change?**. The rows show the recovery options and the columns show their outcomes under each required scenario. Expand the scenario details to view the search results. JSON contains the measured outcomes and replay hashes. Markdown summarizes the same frozen study.

This policy applies to comparable, single-cause quota replays. Existing verification remains in place for other mechanisms. The investigation workflow keeps its current probe ordering. Information-gain-based selection would need estimated probe costs and evidence likelihoods.
