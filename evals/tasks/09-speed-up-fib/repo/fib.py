def fib(n):
    """Return the n-th Fibonacci number (fib(0) == 0, fib(1) == 1).

    Raises ValueError for negative n and TypeError for non-integers.
    """
    if not isinstance(n, int) or isinstance(n, bool):
        raise TypeError("n must be an int")
    if n < 0:
        raise ValueError("n must be >= 0")
    if n < 2:
        return n
    return fib(n - 1) + fib(n - 2)
