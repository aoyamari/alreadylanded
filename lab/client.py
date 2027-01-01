"""Runs inside the Sprite: hand actions to the agent's own delivery code. Usage: client.py BASE PATH HOME WORKERS [ACTION_ID...]"""
import os, sys
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent.outbox import deliver

base, path, home, workers, *ids = sys.argv[1:]
os.makedirs(home, exist_ok=True)


def one(i):
    if "/repos/" in path:
        payload = {"title": i, "body": "Experiment issue. Safe to close."}
    else:
        payload = {"text": f"message {i}", "action": i}
    return deliver(base, path, {"id": i, "payload": payload}, home)


with ThreadPoolExecutor(int(workers)) as ex:
    print(list(ex.map(one, ids)))
