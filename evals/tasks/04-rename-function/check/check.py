import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
FAILURES: list[str] = []


def expect(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def finish() -> None:
    if FAILURES:
        print("FAILED:")
        for f in FAILURES:
            print(" -", f)
        sys.exit(1)
    print("all checks passed")

import importlib

pricing = importlib.import_module("shop.pricing")
expect(hasattr(pricing, "compute_total"), "shop.pricing.compute_total exists")
expect(not hasattr(pricing, "calc_total"), "no calc_total alias left in shop.pricing")
leftovers = [
    str(p) for p in Path(".").rglob("*.py")
    if ".eval-check" not in p.parts and "calc_total" in p.read_text(encoding="utf-8")
]
expect(not leftovers, f"calc_total still mentioned in {leftovers}")
from shop.cart import Cart
from shop.report import daily_report
cart = Cart()
cart.add(5.0, 3)
cart.add(2.5)
expect(cart.total() == 21.0, f"Cart.total() = {cart.total()}")
expect(daily_report([[(10.0, 1)], [(1.0, 5)]]) == {"orders": 2, "revenue": 18.0}, "daily_report")
result = subprocess.run([sys.executable, "-m", "unittest", "-q"], capture_output=True, text=True)
expect(result.returncode == 0, "repo tests pass:\n" + result.stderr[-500:])
finish()
