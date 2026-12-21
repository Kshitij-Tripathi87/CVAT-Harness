import sys
import time
from sentinel.runtime.supervisor import supervise


def test_external_watchdog_kills_hung_child():
    script = "from sentinel.runtime.supervisor import hard_deadline; import time\nwith hard_deadline(.2):\n time.sleep(60)"
    start = time.monotonic()
    assert supervise([sys.executable, "-c", script], startup_seconds=5, interval=.02) == 124
    assert time.monotonic() - start < 5


def test_external_watchdog_preserves_normal_exit():
    script = "from sentinel.runtime.supervisor import hard_deadline\nwith hard_deadline(3):\n pass"
    assert supervise([sys.executable, "-c", script], startup_seconds=5) == 0


def test_startup_deadline_kills_unresponsive_child():
    assert supervise([sys.executable, "-c", "import time; time.sleep(60)"],
                     startup_seconds=.2, interval=.02) == 124
