"""One worker of a distributed job. Like torchrun, it holds its GPU and waits until every rank is there.

Rank 0 listens. The others connect, send their rank, and start when rank 0 says so.
"""

import os
import socket
import time


def lead(server: socket.socket, world: int) -> None:
    peers: dict[bytes, socket.socket] = {}
    while len(peers) < world - 1:
        peer, _ = server.accept()
        peers[peer.recv(8)] = peer  # a rank that reconnects replaces its old connection
        print(f"{len(peers) + 1} of {world} workers are here", flush=True)
    for peer in peers.values():
        peer.sendall(b"go")
        peer.close()


def follow(rank: int, address: tuple[str, int]) -> None:
    while True:
        try:
            with socket.create_connection(address, timeout=2) as leader:
                leader.sendall(b"%8d" % rank)
                leader.settimeout(None)
                if leader.recv(2) == b"go":
                    return
        except OSError:
            pass  # rank 0 has no node yet, or is still starting
        time.sleep(0.2)


def main() -> None:
    rank, world = int(os.environ["JOB_COMPLETION_INDEX"]), int(os.environ["WORLD_SIZE"])
    port = int(os.environ["LEADER_PORT"])
    if rank == 0:
        with socket.create_server(("", port)) as server:
            lead(server, world)
    else:
        follow(rank, (os.environ["LEADER_HOST"], port))
    print("training", flush=True)
    time.sleep(float(os.environ["TRAIN_SECONDS"]))


if __name__ == "__main__":
    main()
