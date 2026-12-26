"""示例测试：检查斐波那契数列的前几项。"""

import pytest

import moonkite_fib


def test_first_terms():
    assert [moonkite_fib.fib(n) for n in range(11)] == [0, 1, 1, 2, 3, 5, 8, 13, 21, 34, 55]


def test_negative_argument():
    with pytest.raises(ValueError):
        moonkite_fib.fib(-1)


def test_ten_millionth_term():
    # 示例里的“已知失败”：在 3.15 的解释器上会超时，见 port.json 的 test.known_failures。
    assert moonkite_fib.fib(10_000_000) > 0
