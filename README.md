# ChessVault

Hide any file inside a collection of real-looking chess games, then rebuild the original file byte-for-byte.

ChessVault is a steganography experiment. It treats a file as a stream of bits and spends those bits choosing
which move to play in each chess position. The move a human might plausibly play carries the data. Replaying the
games and reading back the choices recovers the file exactly, protected by Reed-Solomon error correction.

## Try it right now (no setup)

A prebuilt **`viewer.html`** and the demo database **`chessvault.db`** ship with the repo. Just open
`viewer.html` in any browser to browse all 3,342 games: filter them, sort them, and click one to replay it on a
board. No Python, no server, no downloads. This works out of the box because the viewer has every game embedded
inside it.

Everything else below (lc0, Stockfish, the Maia weights) is only needed if you want to **encode your own file** or
**decode back to the original**.

## How it works, in short

1. The input file is split into 32-byte chunks. Each chunk gets 16 Reed-Solomon repair bytes (so up to 8 bad
   bytes per chunk can be corrected on the way back).
2. For every move, the **Maia 1500** neural net (run through **lc0** on the GPU) scores the legal moves by how
   likely a ~1500-rated human is to play them. Moves at 4% or higher are kept, sorted, and trimmed to a power of
   two (1, 2, 4, 8 or 16 candidates).
3. A list of 4 candidates stores 2 bits, a list of 8 stores 3 bits, and so on. The next bits of the file pick
   which candidate to play.
4. When a chunk's bits run out, **Stockfish** finishes the game to a real result (checkmate, stalemate or a draw
   rule). Those finishing moves carry no data and are ignored on decode.
5. Games are stored as PGN in a SQLite database (`chessvault.db`).

Decoding runs the same path backwards: replay each game, rebuild the identical candidate list at every move, read
back the chosen index as bits, let Reed-Solomon repair any slips, and reassemble the chunks.

The encoder and decoder must build the **same** candidate list at each position, so both share one function,
`filter_moves` in `chessVaultLc0.py`.

## Files

| File | Purpose |
|------|---------|
| `viewer.html` | Prebuilt game browser. Open in any browser, no server needed. Ships with the repo. |
| `chessvault.db` | Demo database: a ~39 KB file encoded into 3,342 games. Ships with the repo. |
| `build_viewer.py` | Rebuild `viewer.html` from a database. |
| `chessVaultGPUEncoder.py` | Encode a file into chess games in `chessvault.db`. |
| `chessVaultGPUDecoder.py` | Decode the games back into the original file. |
| `chessVaultLc0.py` | Lightweight lc0 + Stockfish UCI clients and the shared `filter_moves` rule. Required by both the encoder and decoder. |

## The viewer

`viewer.html` is a standalone page: filter games by result, estimated rating, length, blunders and data stored,
sort them, and click any game to replay it on a board (arrow keys step through moves).

The repo already includes a prebuilt `viewer.html` built from the bundled `chessvault.db`, so you can open it
straight away. If you re-encode a file (or want to regenerate the page), rebuild it from any database:

```bash
python build_viewer.py                 # reads chessvault.db, writes viewer.html
python build_viewer.py my.db out.html  # any database, any output name
```

> Estimated rating, accuracy and blunder count are **cosmetic**. They are derived from how far down the candidate
> list each move sat, not from real engine analysis. "Bits stored" is the real amount of file data a game carries.

## Requirements

- Python 3.10+
- Python packages (see `requirements.txt`): `python-chess`, `reedsolo`, `tqdm`
- [lc0](https://github.com/LeelaChessZero/lc0/releases) with a CUDA/GPU backend
- The [Maia 1500](https://github.com/CSSLab/maia-chess) weights file (`maia-1500.pb.gz`)
- [Stockfish](https://stockfishchess.org/download/) executable (used only to finish games)

These large binaries and weights are **not** included in the repo (see `.gitignore`). Download them and place them
in the project folder, then adjust the path constants at the top of the encoder/decoder if your filenames differ.

## Usage

Install the Python dependencies:

```bash
pip install -r requirements.txt
```

Encode a file (edit `INPUT_VIDEO` at the top of the encoder to point at your file):

```bash
python chessVaultGPUEncoder.py
```

Decode it back:

```bash
python chessVaultGPUDecoder.py
```

Build the game browser from the database:

```bash
python build_viewer.py            # reads chessvault.db, writes viewer.html
python build_viewer.py my.db out.html
```

## Key settings

Edit these at the top of `chessVaultGPUEncoder.py` (and the matching ones elsewhere). Changing any of them means the
old database will no longer decode, so re-encode after a change.

| Setting | Default | Effect |
|---------|---------|--------|
| `CHUNK_BYTES` | 32 | Bytes of data per chunk. Bigger = less error-correction overhead, fewer moves. Must match `chunk_size` in the decoder. |
| `ECC_BYTES` | 16 | Reed-Solomon repair bytes per chunk; corrects up to `ECC_BYTES / 2` bad bytes. |
| `MIN_PROB` | 4.0 | (`chessVaultLc0.py`) Minimum Maia probability for a move to be a candidate. |
| `FINISH_DEPTH` | 5 | Stockfish search depth when finishing a game. |
| `MAX_GAME_PLY` | 400 | Safety cap on game length. |
| `NUM_WORKERS` | up to 8 | Parallel worker processes, each with its own lc0 + Stockfish. |

## Performance note

Every data-carrying move needs one neural-net call, and each call evaluates a single position, so the GPU spends
most of its time waiting on round-trips. A ~39 KB file becomes a few thousand games in roughly 12-13 minutes on an
RTX 4060. A batched approach (one GPU call per step across all games at once) could be several times faster but
requires reproducing lc0's input and policy formats exactly; it is not implemented here.

## License

MIT. See `LICENSE`.

## Credits

Built on [Leela Chess Zero](https://lczero.org/), [Maia Chess](https://maiachess.com/),
[Stockfish](https://stockfishchess.org/) and [python-chess](https://python-chess.readthedocs.io/).
