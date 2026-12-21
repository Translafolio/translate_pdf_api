"""Code that changes its process for good, run in one of its own."""

import multiprocessing
from collections.abc import Callable
from multiprocessing.connection import Connection


def in_new_process(target: Callable[[Connection], None]) -> object:
    """Run a function in a new process and return what it sent back."""
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=target, args=(sender,))
    process.start()
    sender.close()
    try:
        if not receiver.poll(60):
            raise TimeoutError("The process did not answer")
        result: object = receiver.recv()
    finally:
        process.join(10)
        if process.is_alive():
            process.kill()
    return result
