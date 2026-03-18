#!/usr/bin/env python3
"""Sample Python file used as a test fixture."""


def greet(name: str) -> str:
    return f"Hello, {name}!"


class Counter:
    def __init__(self, start: int = 0) -> None:
        self.value = start

    def increment(self) -> None:
        self.value += 1

    def reset(self) -> None:
        self.value = 0


if __name__ == "__main__":
    print(greet("world"))
