"""Randomized 802.11 regression on iris_top.

Env vars (set by run.py --scenario/--seed):
    APERTURE_SCENARIO   scenario name under asic/dv/iris/scenarios, or a YAML path (default smoke)
    APERTURE_SEED       stream seed (default 1)
    APERTURE_RESULTS_DIR where results.jsonl / summary.json / failures go (default ./results)
"""
import os

import cocotb

from dv.common.wifi.env import IrisEnv, load_scenario
from dv.common.wifi.scoreboard import Scoreboard


@cocotb.test()
async def iris_rand_test(dut):
    cfg = load_scenario(os.environ.get("APERTURE_SCENARIO", "smoke"))
    env = IrisEnv(dut, cfg, seed=int(os.environ.get("APERTURE_SEED", "1")))
    results, summary = await env.run()
    Scoreboard.assert_no_hard_fails(results, summary)
