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

from orders.models import Item, Order
from orders.pricing import total
from orders.serialize import from_dict, to_dict

expect(total(Order(1, [Item("a", 2.5, 2), Item("b", 1.0)])) == 6.0, "no discount unchanged")
try:
    expect(total(Order(1, [Item("a", 10.0, 3)], discount_percent=15)) == 25.5, "15% off 30")
    expect(total(Order(2, [Item("a", 9.99, 3)], discount_percent=33.3)) == 19.99, "rounding")
    expect(total(Order(3, [Item("a", 5.0)], discount_percent=100)) == 0.0, "100% off")
    d = to_dict(Order(4, [Item("x", 1.0)], discount_percent=12.5))
    expect(d.get("discount_percent") == 12.5, f"to_dict includes discount: {d}")
    expect(from_dict(d) == Order(4, [Item("x", 1.0)], discount_percent=12.5), "round trip")
    legacy = from_dict({"id": 5, "items": [{"sku": "y", "price": 2.0, "qty": 1}]})
    expect(legacy.discount_percent == 0, "from_dict without discount defaults to 0")
except TypeError as exc:
    FAILURES.append(f"discount_percent not supported: {exc}")
for bad in (-1, 100.5):
    try:
        Order(9, [], discount_percent=bad)
    except ValueError:
        pass
    except TypeError:
        FAILURES.append("discount_percent not supported")
    else:
        FAILURES.append(f"discount {bad} should raise ValueError")
r = subprocess.run([sys.executable, "-m", "unittest", "-v"], capture_output=True, text=True)
expect(r.returncode == 0, "repo tests pass:\n" + r.stderr[-600:])
expect(r.stderr.count(" ... ok") >= 3, "new tests were added")
finish()
