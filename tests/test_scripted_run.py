"""The scripted player's damage estimate (scripts/scripted_run.py).
Run: ~/venvs/nuzlockerl/bin/python -m pytest -q tests/test_scripted_run.py  (from ~/nuzlockeRL)"""
import os, sys
import pytest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
import scripted_run as SR          # it puts the project's src first
import gen4

ROM = os.environ.get("NUZLOCKERL_ROM", os.path.join(ROOT, "roms/plat-kaizo-nightmare-update-final.nds"))
MONFERNO, COMBEE = 391, 415
FEINT, KARATE_CHOP = 364, 2


@pytest.mark.skipif(not os.path.exists(ROM), reason="needs the Kaizo ROM (not in git)")
def test_feint_counts_for_nothing():
    """In Gen 4, Feint fails unless the target protects: a scripted Monferno used it six turns
    running on Mason's Combee and did no damage (PROGRESS §69)."""
    stats = {"atk": 60, "def": 40, "spe": 60, "spa": 50, "spd": 40}
    att = gen4.Mon(pid=1, checksum_ok=True, species=MONFERNO, level=26, hp=75, max_hp=75, stats=stats)
    dfn = gen4.Mon(pid=2, checksum_ok=True, species=COMBEE, level=11, hp=30, max_hp=30, stats=stats)
    assert SR.expected_damage(att, FEINT, dfn) == 0.0
    assert SR.expected_damage(att, KARATE_CHOP, dfn) > 0.0
