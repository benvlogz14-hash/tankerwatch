"""The crash of spring 2020 and a fall to zero, played through the app's own code (tools/fire_drill.py): every check must be OK."""
import asyncio
import importlib.util
import logging
from datetime import date
from pathlib import Path

import pandas as pd

spec = importlib.util.spec_from_file_location("fire_drill", Path(__file__).resolve().parent.parent / "tools/fire_drill.py")
drill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(drill)


def test_spring_2020_and_a_fall_to_zero(tmp_path, capsys):
    async def go():
        prices = drill.prices()
        await drill.drill_race("2020", prices, str(tmp_path))
        s = prices["USO"]
        await drill.drill_bot("2020", s[(s.index >= date(2020, 1, 6)) & (s.index <= date(2020, 5, 1))], str(tmp_path))
        await drill.drill_bot("zero", pd.Series([80, 78, 40, 5, .01, .01], pd.bdate_range("2027-01-04", periods=6).date, dtype=float), str(tmp_path))
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(go())
    finally:
        logging.disable(logging.NOTSET)
    out = capsys.readouterr().out
    assert drill.bad == 0 and out.count("OK ") == 18, out
