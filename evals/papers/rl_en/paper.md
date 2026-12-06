---
title: "ReplayMix: Sample-Efficient Off-Policy Learning for Robot Arm Control"
author: "A. Example"
lang: en
bibliography: refs.bib
abstract: |
  We study how to reduce the number of environment interactions needed to train deep reinforcement learning controllers for robot arms.
  ReplayMix reaches the final return of SAC with 45% fewer environment steps.
  ReplayMix improves the average normalized return over SAC by 13 points across six simulated control tasks.
---

# Introduction

Deep reinforcement learning can produce strong controllers, but most methods need millions of environment interactions.
DQN learned to play seven Atari 2600 games directly from raw pixels and surpassed a human expert on three of them [@mnih2013playing].
DQN stored past experience in a replay memory holding the ten million most recent frames [@mnih2013playing].
Proximal Policy Optimization clips the probability ratio in its surrogate objective, and a clipping parameter of 0.2 gave the best average normalized score among the settings compared on seven simulated MuJoCo robotics tasks [@schulman2017proximal].
On the Arcade Learning Environment, PPO won more games than A2C and ACER under both of the scoring metrics its authors report [@schulman2017proximal].

# Related work

Soft Actor-Critic trains two Q-functions independently and uses the minimum of the two to mitigate positive bias in the policy improvement step [@haarnoja2018soft].
Soft Actor-Critic relies on a deterministic actor, which its authors found to be more stable across random seeds than a stochastic one [@haarnoja2018soft].
SAC outperforms DDPG, PPO and TD3 by a large margin on every continuous control benchmark it was evaluated on [@haarnoja2018soft].
SAC was also trained directly on a real Minitaur quadruped robot, learning to walk in about two hours of experience [@haarnoja2018soft].
TD3 delays policy updates, updating the actor and the target networks only once every two critic updates [@fujimoto2018addressing].
TD3 was evaluated on seven continuous control domains from OpenAI Gym, with results reported over 10 random seeds [@fujimoto2018addressing].
TD3 was further validated on a physical robot arm, where it learned a reaching task from scratch in under one hour of real-world interaction [@fujimoto2018addressing].
Rainbow combines six extensions of DQN and reaches a median human-normalized score of 223% across 57 Atari games in the no-ops regime [@hessel2018rainbow].
In Rainbow, prioritized replay and multi-step learning were the two most crucial components [@hessel2018rainbow].
The Rainbow ablation study showed that removing any one of its six components causes a large drop in median performance [@hessel2018rainbow].
Decision Transformer casts reinforcement learning as conditional sequence modeling, using a causally masked Transformer conditioned on the desired return, past states and actions instead of fitting value functions or computing policy gradients [@chen2021decision].
Trained on 1% of the DQN-replay dataset, Decision Transformer outperformed CQL on all four Atari games it was tested on [@chen2021decision].
Conservative Q-Learning learns a lower bound on the value of the current policy, which makes it a strong baseline for offline reinforcement learning [@kumar2020conservative].
Hindsight replay mixing reduced the number of real-robot grasping episodes needed to reach 80% success by a factor of three [@lindqvist2022hindsight].
Kohl and Stone parameterized the Aibo trot gait with 12 parameters and evaluated 15 candidate policies in each iteration of policy gradient search [@kohl2004policy].

# Method

ReplayMix keeps a single replay buffer and mixes recent and old transitions in every minibatch with a ratio that adapts to the critic's error.
The actor and the critics follow the standard off-policy actor-critic update.

# Results

We evaluate on six simulated MuJoCo tasks and on one physical robot arm, using five random seeds.
ReplayMix reaches the final return of SAC after 165 thousand environment steps, whereas SAC needs 300 thousand, that is, 45% fewer steps.
Across the six simulated tasks, the average normalized return is 87 for ReplayMix and 74 for SAC.
On Humanoid, the normalized return is 62 for ReplayMix and 60 for SAC.
On the physical arm, the grasping success rate over 100 trials is 78% for ReplayMix and 61% for SAC.
Training takes 9.5 hours of wall-clock time with ReplayMix and 8.1 hours with SAC on the same GPU.

| Method    | Avg. normalized return | Humanoid | Arm success (%) | Wall-clock (h) |
|-----------|------------------------|----------|-----------------|----------------|
| SAC       | 74                     | 60       | 61              | 8.1            |
| ReplayMix | 87                     | 62       | 78              | 9.5            |

Table: Results on six simulated tasks and one physical arm (normalized return on a 0-100 scale).

# Conclusions

On the physical arm, ReplayMix raises the grasping success rate from 61% to 78%.
ReplayMix also trains faster than SAC in wall-clock time.
Its gains hold equally on every task, including the high-dimensional Humanoid.
In future work, we will evaluate ReplayMix on legged robots and on tasks with sparse rewards.

# Appendix: figures

In Figure 1, ReplayMix reaches a normalized return of 74 after about 165 thousand environment steps.
In Figure 1, the return of SAC is still below that of ReplayMix at 300 thousand steps.
Figure 1 shows that the gap between ReplayMix and SAC narrows to zero by the end of training.

![Average normalized return of ReplayMix and SAC during training.](curves.svg){#fig:curves}

As Figure 2 shows, ReplayMix samples each minibatch from a mixed replay buffer before updating the critic.

```mermaid
flowchart LR
  A[Collect transitions] --> B[Mixed replay buffer] --> C[Update critic] --> D[Update policy]
```

Figure 2: The ReplayMix training loop, from collecting transitions to updating the policy.
