import io
import math
import os
import sqlite3
from concurrent.futures import ProcessPoolExecutor
import chess
import chess.pgn
from reedsolo import RSCodec
from tqdm import tqdm
from chessVaultLc0 import Lc0, filter_moves

DB_PATH = "chessvault.db"
OUTPUT_VIDEO = "reconstructed_rick_gpu.mp4"
LC0_PATH = r"lc0-v0.33.0-rc0-windows-gpu-nvidia-cuda11\lc0.exe"
WEIGHTS_PATH = "maia-1500.pb.gz"
NUM_WORKERS = min(8, os.cpu_count() or 4)
WINDOW = 16  # positions sent to lc0 per pipelined batch

worker_lc0 = None


def init_worker(lc0_path, weights_path):
    global worker_lc0
    worker_lc0 = Lc0(lc0_path, weights_path)


def decode_group_worker(args):
    group_idx, pgn_list, ecc_bytes, expected_raw_len = args
    rsc = RSCodec(ecc_bytes)
    total_protected_bits = (expected_raw_len + ecc_bytes) * 8
    recovered_bits = []
    bits_collected = 0

    for pgn_str in pgn_list:
        if bits_collected >= total_protected_bits:
            break
        game = chess.pgn.read_game(io.StringIO(pgn_str))
        moves_in_game = list(game.mainline_moves())
        uci_all = [m.uci() for m in moves_in_game]
        board = game.board()

        pos = 0
        while pos < len(moves_in_game) and bits_collected < total_protected_bits:
            end = min(pos + WINDOW, len(moves_in_game))
            # Positions are known in advance, so ask lc0 for the whole window at once.
            # Skip forced moves (single legal move) since they carry no bits.
            history = [uci_all[:i] for i in range(pos, end)]
            policies = worker_lc0.policies(history)

            for offset, policy in enumerate(policies):
                if bits_collected >= total_protected_bits:
                    break
                move = moves_in_game[pos + offset]
                moves = filter_moves(board, policy)
                capacity = int(math.log2(len(moves))) if len(moves) > 1 else 0
                if capacity > 0:
                    move_index = moves.index(move) if move in moves else 0
                    bits_needed = min(capacity, total_protected_bits - bits_collected)
                    recovered_bits.append(format(move_index, f"0{capacity}b")[:bits_needed])
                    bits_collected += bits_needed
                board.push(move)
            pos = end

    bitstream = "".join(recovered_bits).ljust(total_protected_bits, "0")
    protected_bytes = bytes(int(bitstream[i * 8 : (i + 1) * 8], 2) for i in range(len(bitstream) // 8))
    decoded_block = bytes(rsc.decode(protected_bytes)[0])
    return group_idx, decoded_block


def main():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT id, original_bytes, ecc_bytes FROM videos ORDER BY id DESC LIMIT 1")
    video_id, original_bytes, ecc_bytes = cur.fetchone()

    cur.execute("SELECT chunk_index, pgn_text FROM chess_games WHERE video_id = ? ORDER BY chunk_index ASC", (video_id,))
    rows = cur.fetchall()
    conn.close()

    chunk_size = 32
    num_chunks = math.ceil(original_bytes / chunk_size)
    grouped_pgns = [[] for _ in range(num_chunks)]

    for _, pgn_text in rows:
        header_line = [line for line in pgn_text.splitlines() if line.startswith('[White "Maia_')][0]
        batch_id = int(header_line.split("_")[1])
        grouped_pgns[batch_id].append(pgn_text)

    tasks = []
    for idx in range(num_chunks):
        expected_len = min(chunk_size, original_bytes - idx * chunk_size)
        tasks.append((idx, grouped_pgns[idx], ecc_bytes, expected_len))

    rebuilt_blocks = [b""] * num_chunks
    with ProcessPoolExecutor(
        max_workers=NUM_WORKERS,
        initializer=init_worker,
        initargs=(LC0_PATH, WEIGHTS_PATH)
    ) as executor:
        for idx, data in tqdm(executor.map(decode_group_worker, tasks, chunksize=2), total=len(tasks), desc="GPU Decoding & Healing"):
            rebuilt_blocks[idx] = data

    with open(OUTPUT_VIDEO, "wb") as f:
        f.write(b"".join(rebuilt_blocks))

    print(f"Reconstructed '{OUTPUT_VIDEO}' ({original_bytes:,} bytes verified with Reed-Solomon ECC).")


if __name__ == "__main__":
    main()
