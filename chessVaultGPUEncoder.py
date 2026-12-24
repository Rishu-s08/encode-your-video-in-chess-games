import math
import os
import sqlite3
from concurrent.futures import ProcessPoolExecutor
import chess
import chess.pgn
from reedsolo import RSCodec
from tqdm import tqdm
from chessVaultLc0 import Lc0, Stockfish, filter_moves

DB_PATH = "chessvault.db"
INPUT_VIDEO = "impVideoCom.mp4"
LC0_PATH = r"lc0-v0.33.0-rc0-windows-gpu-nvidia-cuda11\lc0.exe"
WEIGHTS_PATH = "maia-1500.pb.gz"
STOCKFISH_PATH = os.path.abspath("stockfish-windows-x86-64-universal.exe")

ECC_BYTES = 16
CHUNK_BYTES = 32
NUM_WORKERS = min(8, os.cpu_count() or 4)

# Once the payload bits run out, the game is finished with Stockfish so it ends
# in a real result (mate, stalemate, draw rule) instead of stopping mid-game.
FINISH_DEPTH = 5
MAX_GAME_PLY = 400
MIN_PLY_FOR_DRAW_CLAIM = 60

worker_lc0 = None
worker_sf = None


def init_worker(lc0_path, weights_path, stockfish_path):
    global worker_lc0, worker_sf
    worker_lc0 = Lc0(lc0_path, weights_path)
    worker_sf = Stockfish(stockfish_path)


def init_db(db_path):
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.executescript("""
        DROP TABLE IF EXISTS chess_games;
        DROP TABLE IF EXISTS videos;

        CREATE TABLE videos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            total_games INTEGER,
            total_bits INTEGER,
            original_bytes INTEGER,
            ecc_bytes INTEGER,
            codec_used TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE chess_games (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            video_id INTEGER,
            chunk_index INTEGER,
            pgn_text TEXT,
            total_moves INTEGER,
            bits_stored INTEGER,
            bits_per_move REAL,
            estimated_elo INTEGER,
            accuracy_pct REAL,
            blunder_count INTEGER,
            result TEXT,
            FOREIGN KEY (video_id) REFERENCES videos(id)
        );

        CREATE INDEX idx_elo ON chess_games(estimated_elo);
        CREATE INDEX idx_density ON chess_games(bits_per_move);
        CREATE INDEX idx_chunk ON chess_games(chunk_index);
    """)
    conn.commit()
    return conn


def encode_worker(args):
    batch_id, data_block = args
    rsc = RSCodec(ECC_BYTES)
    protected_bytes = bytes(rsc.encode(data_block))
    bitstream = "".join(f"{b:08b}" for b in protected_bytes)
    total_bits = len(bitstream)

    games_output = []
    bit_cursor = 0
    part_num = 0

    while bit_cursor < total_bits:
        board = chess.Board()
        game = chess.pgn.Game()
        game.headers["Event"] = "ChessVault GPU Neural Stream"
        game.headers["White"] = f"Maia_{batch_id:04d}_{part_num}_W"
        game.headers["Black"] = f"Maia_{batch_id:04d}_{part_num}_B"
        node = game

        uci_moves = []
        bits_in_game = 0
        ply_count = 0
        rank_penalties = []
        blunders = 0

        # Phase 1: carry payload bits via Maia move choice.
        while bit_cursor < total_bits and not board.is_game_over() and ply_count < MAX_GAME_PLY:
            if board.legal_moves.count() > 1:
                moves = filter_moves(board, worker_lc0.policy(uci_moves))
            else:
                moves = list(board.legal_moves)
            capacity = int(math.log2(len(moves))) if len(moves) > 1 else 0

            if capacity == 0:
                chosen_move = moves[0]
                move_index = 0
            else:
                slice_bits = bitstream[bit_cursor : bit_cursor + capacity]
                actual_read = len(slice_bits)
                if actual_read < capacity:
                    slice_bits = slice_bits.ljust(capacity, "0")
                move_index = int(slice_bits, 2)
                chosen_move = moves[move_index]
                bit_cursor += actual_read
                bits_in_game += actual_read

            rank_penalties.append(move_index * 18)
            if move_index >= 5:
                blunders += 1

            uci_moves.append(chosen_move.uci())
            board.push(chosen_move)
            node = node.add_variation(chosen_move)
            ply_count += 1

        # Phase 2: payload done, play the game out. The decoder ignores these moves.
        if bit_cursor >= total_bits:
            while ply_count < MAX_GAME_PLY and not board.is_game_over(claim_draw=ply_count >= MIN_PLY_FOR_DRAW_CLAIM):
                move = worker_sf.best_move(uci_moves, FINISH_DEPTH)
                uci_moves.append(move.uci())
                board.push(move)
                node = node.add_variation(move)
                ply_count += 1

        avg_loss = sum(rank_penalties) / max(len(rank_penalties), 1)
        accuracy = round(max(40.0, min(99.5, 98.0 - (avg_loss * 0.45))), 1)
        est_elo = int(max(950, min(2450, 2250 - (avg_loss * 9.0))))
        bits_per_move = round(bits_in_game / max(ply_count, 1), 3)

        result = board.result(claim_draw=True)
        game.headers["Result"] = result
        game.headers["WhiteElo"] = str(est_elo)
        game.headers["BlackElo"] = str(est_elo)

        games_output.append((
            batch_id * 100 + part_num,
            str(game),
            ply_count,
            bits_in_game,
            bits_per_move,
            est_elo,
            accuracy,
            blunders,
            result
        ))
        part_num += 1

    return games_output


def main():
    if not all(os.path.exists(p) for p in (LC0_PATH, WEIGHTS_PATH, STOCKFISH_PATH)):
        print("Missing lc0.exe, maia-1500.pb.gz or the stockfish exe in current folder.")
        return
    if not os.path.exists(INPUT_VIDEO):
        print(f"Missing {INPUT_VIDEO}.")
        return

    with open(INPUT_VIDEO, "rb") as f:
        raw_data = f.read()

    original_len = len(raw_data)
    blocks = [raw_data[i : i + CHUNK_BYTES] for i in range(0, original_len, CHUNK_BYTES)]
    tasks = [(idx, block) for idx, block in enumerate(blocks)]

    conn = init_db(DB_PATH)
    cur = conn.cursor()

    cur.execute(
        "INSERT INTO videos (title, total_games, total_bits, original_bytes, ecc_bytes, codec_used) VALUES (?, 0, ?, ?, ?, ?)",
        (os.path.basename(INPUT_VIDEO), original_len * 8, original_len, ECC_BYTES, "GPU-LC0-Maia1500-Filtered-RS16-Finished")
    )
    video_id = cur.lastrowid

    all_games = []
    with ProcessPoolExecutor(
        max_workers=NUM_WORKERS,
        initializer=init_worker,
        initargs=(LC0_PATH, WEIGHTS_PATH, STOCKFISH_PATH)
    ) as executor:
        for game_batch in tqdm(executor.map(encode_worker, tasks, chunksize=2), total=len(tasks), desc="GPU Encoding Batches"):
            all_games.extend(game_batch)

    all_games.sort(key=lambda x: x[0])

    for final_idx, (_, pgn_str, moves, bits, density, elo, acc, blunders, res) in enumerate(all_games):
        cur.execute(
            """
            INSERT INTO chess_games (
                video_id, chunk_index, pgn_text, total_moves,
                bits_stored, bits_per_move, estimated_elo,
                accuracy_pct, blunder_count, result
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (video_id, final_idx, pgn_str, moves, bits, density, elo, acc, blunders, res)
        )

    cur.execute("UPDATE videos SET total_games = ? WHERE id = ?", (len(all_games), video_id))
    conn.commit()
    conn.close()
    print(f"Encoded {original_len:,} bytes into {len(all_games)} GPU neural chess games in '{DB_PATH}'.")


if __name__ == "__main__":
    main()
