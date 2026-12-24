"""Export the games in chessvault.db to a single self-contained viewer.html.

The viewer is a chess game browser: filter by rating, length, result, density and blunders,
click a game to replay it move by move on a board. No web server needed, just open the file.

Usage:
    python build_viewer.py            # reads chessvault.db, writes viewer.html
    python build_viewer.py my.db out.html
"""
import io
import json
import sqlite3
import sys

import chess
import chess.pgn


def pgn_to_moves(pgn_text):
    """Return the game's moves as SAN and UCI lists so the browser doesn't need a chess engine."""
    game = chess.pgn.read_game(io.StringIO(pgn_text))
    board = game.board()
    san, uci = [], []
    for move in game.mainline_moves():
        san.append(board.san(move))
        uci.append(move.uci())
        board.push(move)
    return san, uci


def load_games(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    vid = conn.execute(
        "SELECT title, original_bytes, total_games, codec_used FROM videos ORDER BY id DESC LIMIT 1"
    ).fetchone()
    video = dict(vid) if vid else {}

    rows = conn.execute(
        """SELECT id, chunk_index, pgn_text, total_moves, bits_stored, bits_per_move,
                  estimated_elo, accuracy_pct, blunder_count, result
           FROM chess_games ORDER BY chunk_index ASC"""
    ).fetchall()
    conn.close()

    games = []
    for r in rows:
        san, uci = pgn_to_moves(r["pgn_text"])
        games.append({
            "id": r["id"],
            "idx": r["chunk_index"],
            "elo": r["estimated_elo"],
            "acc": r["accuracy_pct"],
            "blunders": r["blunder_count"],
            "bits": r["bits_stored"],
            "bpm": r["bits_per_move"],
            "plies": r["total_moves"],
            "result": r["result"],
            "san": san,
            "uci": uci,
        })
    return video, games


def build(db_path="chessvault.db", out_path="viewer.html"):
    video, games = load_games(db_path)
    payload = json.dumps({"video": video, "games": games}, separators=(",", ":"))
    html = HTML_TEMPLATE.replace("/*__DATA__*/", payload)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    total_plies = sum(g["plies"] for g in games)
    total_bits = sum(g["bits"] for g in games)
    print(f"Wrote {out_path}: {len(games)} games, {total_plies:,} plies, {total_bits:,} bits "
          f"from '{video.get('title', '?')}'.")


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ChessVault Game Browser</title>
<style>
  :root{
    --bg:#0e1013; --panel:#171a20; --panel2:#1f242c; --line:#2b313b;
    --text:#e6e8ec; --dim:#98a1b0; --gold:#f2c46d; --blue:#7fb2f0; --green:#8fd18f; --red:#f08a8a;
    --light:#e9edf2; --dark:#6f7b8a;
  }
  *{box-sizing:border-box;}
  body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 "Segoe UI",system-ui,sans-serif;}
  header{padding:18px 24px;border-bottom:1px solid var(--line);display:flex;align-items:baseline;gap:16px;flex-wrap:wrap;}
  header h1{margin:0;font-size:22px;color:var(--gold);}
  header .meta{color:var(--dim);font-size:13px;}
  .wrap{display:grid;grid-template-columns:minmax(360px,1fr) 520px;gap:0;height:calc(100vh - 63px);}
  @media(max-width:1000px){.wrap{grid-template-columns:1fr;height:auto;}}
  /* ---- left: filters + list ---- */
  .left{display:flex;flex-direction:column;min-height:0;border-right:1px solid var(--line);}
  .filters{padding:16px 20px;border-bottom:1px solid var(--line);display:grid;grid-template-columns:1fr 1fr;gap:12px 18px;}
  .filters label{display:block;font-size:12px;color:var(--dim);margin-bottom:4px;text-transform:uppercase;letter-spacing:.04em;}
  .filters .full{grid-column:1 / -1;}
  select,input[type=search]{width:100%;background:var(--panel2);border:1px solid var(--line);color:var(--text);
    border-radius:8px;padding:7px 10px;font-size:14px;}
  .range{display:flex;align-items:center;gap:8px;}
  .range input{flex:1;}
  .range output{font-variant-numeric:tabular-nums;color:var(--gold);min-width:42px;text-align:right;font-size:13px;}
  .count{padding:10px 20px;color:var(--dim);font-size:13px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;}
  .list{overflow:auto;flex:1;min-height:200px;}
  .row{display:grid;grid-template-columns:54px 1fr auto;gap:10px;align-items:center;padding:10px 20px;
    border-bottom:1px solid #20242c;cursor:pointer;}
  .row:hover{background:var(--panel);}
  .row.active{background:#223049;}
  .row .gid{color:var(--dim);font-variant-numeric:tabular-nums;font-size:13px;}
  .row .mid .res{font-weight:600;}
  .row .mid .sub{color:var(--dim);font-size:12px;}
  .pill{font-size:11px;padding:2px 8px;border-radius:20px;background:var(--panel2);color:var(--dim);}
  .elo{color:var(--gold);font-weight:600;font-variant-numeric:tabular-nums;}
  .win{color:var(--green);} .loss{color:var(--red);} .draw{color:var(--blue);}
  /* ---- right: board ---- */
  .right{padding:22px;overflow:auto;}
  .board{width:460px;max-width:100%;display:grid;grid-template-columns:repeat(8,1fr);grid-template-rows:repeat(8,1fr);
    border:2px solid var(--line);border-radius:6px;overflow:hidden;margin:0 auto;}
  /* aspect-ratio keeps every cell a perfect square, so empty squares don't collapse. */
  .sq{aspect-ratio:1;display:flex;align-items:center;justify-content:center;font-size:42px;line-height:1;user-select:none;}
  .sq.l{background:var(--light);} .sq.d{background:var(--dark);}
  /* Use the solid glyph for both sides and set colour here, so white vs black is unmistakable. */
  .sq .pc{line-height:1;}
  .sq .pc.w{color:#fff;text-shadow:0 0 1px #000,0 0 1px #000,0 1px 2px rgba(0,0,0,.45);}
  .sq .pc.b{color:#111;text-shadow:0 0 1px #fff,0 0 1px #fff,0 1px 2px rgba(0,0,0,.45);}
  .sq.from,.sq.to{box-shadow:inset 0 0 0 4px rgba(242,196,109,.75);}
  .ctrl{display:flex;align-items:center;justify-content:center;gap:8px;margin:16px 0 10px;}
  .ctrl button{background:var(--panel2);border:1px solid var(--line);color:var(--text);border-radius:8px;
    padding:8px 14px;font-size:16px;cursor:pointer;}
  .ctrl button:hover{background:var(--panel);}
  .ctrl .pos{color:var(--dim);font-variant-numeric:tabular-nums;min-width:120px;text-align:center;}
  .gameinfo{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-top:12px;}
  .gameinfo h3{margin:0 0 10px;color:var(--blue);font-size:15px;}
  .stats{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;}
  .stat{background:var(--panel2);border-radius:8px;padding:8px 10px;}
  .stat .n{font-size:17px;font-weight:700;color:var(--gold);}
  .stat .l{font-size:11px;color:var(--dim);text-transform:uppercase;letter-spacing:.04em;}
  .moves{margin-top:12px;font-variant-numeric:tabular-nums;font-size:13px;line-height:1.9;color:var(--dim);
    max-height:150px;overflow:auto;}
  .moves b{color:var(--text);} .moves .cur{background:var(--gold);color:#000;border-radius:4px;padding:0 4px;}
  .empty{color:var(--dim);text-align:center;padding:60px 20px;}
  .note{color:var(--dim);font-size:12px;margin-top:12px;line-height:1.6;}
</style>
</head>
<body>
<header>
  <h1>&#9823; ChessVault Game Browser</h1>
  <span class="meta" id="hmeta"></span>
</header>
<div class="wrap">
  <div class="left">
    <div class="filters">
      <div class="full">
        <label>Search (game # or result)</label>
        <input type="search" id="q" placeholder="e.g. 1-0  or  1234">
      </div>
      <div>
        <label>Result</label>
        <select id="fResult">
          <option value="">Any</option>
          <option value="1-0">White wins</option>
          <option value="0-1">Black wins</option>
          <option value="1/2-1/2">Draw</option>
        </select>
      </div>
      <div>
        <label>Sort by</label>
        <select id="sort">
          <option value="idx">Game order</option>
          <option value="elo-desc">Rating high&rarr;low</option>
          <option value="elo-asc">Rating low&rarr;high</option>
          <option value="plies-desc">Longest</option>
          <option value="plies-asc">Shortest</option>
          <option value="bits-desc">Most data</option>
        </select>
      </div>
      <div class="full">
        <label>Min rating <span id="eloOut" class="elo"></span></label>
        <div class="range"><input type="range" id="fElo" min="0" max="3000" step="50"><output id="eloV"></output></div>
      </div>
      <div class="full">
        <label>Min length (plies)</label>
        <div class="range"><input type="range" id="fPly" min="0" max="400" step="5"><output id="plyV"></output></div>
      </div>
      <div>
        <label>Max blunders</label>
        <select id="fBlund">
          <option value="">Any</option>
          <option value="0">0 (clean)</option>
          <option value="3">&le; 3</option>
          <option value="10">&le; 10</option>
        </select>
      </div>
      <div>
        <label>Min data / game (bits)</label>
        <select id="fBits">
          <option value="0">Any</option>
          <option value="50">&ge; 50</option>
          <option value="100">&ge; 100</option>
          <option value="200">&ge; 200</option>
        </select>
      </div>
    </div>
    <div class="count"><span id="count"></span><span id="reset" style="cursor:pointer;color:var(--gold)">reset filters</span></div>
    <div class="list" id="list"></div>
  </div>
  <div class="right">
    <div id="pane" class="empty">Pick a game on the left to replay it.</div>
  </div>
</div>

<script>
const DATA = /*__DATA__*/;
const GAMES = DATA.games, VIDEO = DATA.video;

// ---- minimal chess board replay (no rules engine needed; we trust stored UCI) ----
// Solid (filled) glyphs for every piece; colour is applied by CSS class w/b, so the two
// sides never blend together on a dark board. Upper-case = white, lower-case = black.
const GLYPH = {P:"\u265F",N:"\u265E",B:"\u265D",R:"\u265C",Q:"\u265B",K:"\u265A",
               p:"\u265F",n:"\u265E",b:"\u265D",r:"\u265C",q:"\u265B",k:"\u265A"};
function startBoard(){
  // rank 8 -> rank 1, each file a..h
  const b={};
  const back="rnbqkbnr";
  for(let f=0;f<8;f++){ b[sq(f,7)]=back[f]; b[sq(f,6)]="p"; b[sq(f,1)]="P"; b[sq(f,0)]=back[f].toUpperCase(); }
  return b;
}
function sq(file,rank){ return "abcdefgh"[file]+(rank+1); }
function applyUci(b,u){
  const from=u.slice(0,2), to=u.slice(2,4), promo=u[4];
  let pc=b[from]; delete b[from];
  // en passant: pawn moves diagonally to empty square
  if((pc==="P"||pc==="p") && from[0]!==to[0] && !b[to]){
    const capRank = pc==="P" ? to[1]-1 : to[1];  // captured pawn behind the target
    delete b[to[0]+capRank];
  }
  // castling: king moves two files, shuffle the rook
  if((pc==="K"||pc==="k") && Math.abs(from.charCodeAt(0)-to.charCodeAt(0))===2){
    const rank=from[1];
    if(to[0]==="g"){ b["f"+rank]=b["h"+rank]; delete b["h"+rank]; }
    else { b["d"+rank]=b["a"+rank]; delete b["a"+rank]; }
  }
  if(promo){ pc = pc==="P" ? promo.toUpperCase() : promo.toLowerCase(); }
  b[to]=pc;
  return {from,to};
}

let cur=null, ply=0, positions=[], lastMove=[];
function buildPositions(g){
  const b=startBoard(); positions=[{board:Object.assign({},b),mv:null}];
  for(const u of g.uci){ const mv=applyUci(b,u); positions.push({board:Object.assign({},b),mv:[mv.from,mv.to]}); }
}
function renderBoard(){
  const st=positions[ply], b=st.board, mv=st.mv||[];
  let h='<div class="board">';
  for(let rank=7;rank>=0;rank--){
    for(let file=0;file<8;file++){
      const s=sq(file,rank), dark=(file+rank)%2===0;
      const hl = mv.includes(s) ? (s===mv[0]?" from":" to") : "";
      const piece=b[s];
      const pc=piece?`<span class="pc ${piece===piece.toUpperCase()?'w':'b'}">${GLYPH[piece]}</span>`:"";
      h+=`<div class="sq ${dark?'d':'l'}${hl}">${pc}</div>`;
    }
  }
  h+='</div>';
  document.getElementById("bslot").innerHTML=h;
  document.getElementById("pos").textContent = ply+" / "+(positions.length-1)+" plies";
  renderMoveText();
}
function renderMoveText(){
  const g=cur; let h="";
  for(let i=0;i<g.san.length;i++){
    if(i%2===0) h+=`<b>${i/2+1}.</b> `;
    const cls = (i+1===ply)?"cur":"";
    h+=`<span class="${cls}">${g.san[i]}</span> `;
  }
  const m=document.getElementById("movetext"); if(m){m.innerHTML=h;
    const c=m.querySelector(".cur"); if(c) c.scrollIntoView({block:"nearest"});}
}
function go(p){ ply=Math.max(0,Math.min(positions.length-1,p)); renderBoard(); }

function openGame(g){
  cur=g; buildPositions(g); ply=0;
  const resClass = g.result==="1-0"?"win":g.result==="0-1"?"loss":"draw";
  const resText = g.result==="1-0"?"White won":g.result==="0-1"?"Black won":"Draw";
  document.getElementById("pane").innerHTML = `
    <div id="bslot"></div>
    <div class="ctrl">
      <button onclick="go(0)">&#124;&#9664;</button>
      <button onclick="go(ply-1)">&#9664;</button>
      <span class="pos" id="pos"></span>
      <button onclick="go(ply+1)">&#9654;</button>
      <button onclick="go(positions.length-1)">&#9654;&#124;</button>
    </div>
    <div class="gameinfo">
      <h3>Game #${g.idx} &middot; <span class="${resClass}">${resText}</span></h3>
      <div class="stats">
        <div class="stat"><div class="n">~${g.elo}</div><div class="l">est. rating</div></div>
        <div class="stat"><div class="n">${g.acc}%</div><div class="l">accuracy</div></div>
        <div class="stat"><div class="n">${g.blunders}</div><div class="l">blunders</div></div>
        <div class="stat"><div class="n">${g.plies}</div><div class="l">plies</div></div>
        <div class="stat"><div class="n">${g.bits}</div><div class="l">bits stored</div></div>
        <div class="stat"><div class="n">${g.bpm}</div><div class="l">bits / move</div></div>
      </div>
      <div class="moves" id="movetext"></div>
      <div class="note">Rating, accuracy and blunders are cosmetic estimates from how each move was
        chosen, not real engine analysis. Bits stored is the real amount of the source file carried by this game.</div>
    </div>`;
  renderBoard();
  document.querySelectorAll(".row").forEach(r=>r.classList.toggle("active", +r.dataset.id===g.id));
}

// ---- filtering / list ----
const el=id=>document.getElementById(id);
function currentFilters(){
  return {
    q: el("q").value.trim().toLowerCase(),
    result: el("fResult").value,
    elo: +el("fElo").value,
    ply: +el("fPly").value,
    blund: el("fBlund").value,
    bits: +el("fBits").value,
    sort: el("sort").value,
  };
}
function applyFilters(){
  const f=currentFilters();
  let out=GAMES.filter(g=>{
    if(f.result && g.result!==f.result) return false;
    if(g.elo < f.elo) return false;
    if(g.plies < f.ply) return false;
    if(f.blund!=="" && g.blunders > +f.blund) return false;
    if(g.bits < f.bits) return false;
    if(f.q){ if(!(String(g.idx)===f.q || g.result.includes(f.q))) return false; }
    return true;
  });
  const S=f.sort;
  out.sort((a,b)=>{
    if(S==="elo-desc") return b.elo-a.elo;
    if(S==="elo-asc") return a.elo-b.elo;
    if(S==="plies-desc") return b.plies-a.plies;
    if(S==="plies-asc") return a.plies-b.plies;
    if(S==="bits-desc") return b.bits-a.bits;
    return a.idx-b.idx;
  });
  renderList(out);
}
function renderList(games){
  el("count").textContent = games.length.toLocaleString()+" of "+GAMES.length.toLocaleString()+" games";
  const show=games.slice(0,600);
  const frag=show.map(g=>{
    const resClass=g.result==="1-0"?"win":g.result==="0-1"?"loss":"draw";
    const res=g.result==="1-0"?"1&ndash;0":g.result==="0-1"?"0&ndash;1":"&frac12;&ndash;&frac12;";
    return `<div class="row" data-id="${g.id}">
      <div class="gid">#${g.idx}</div>
      <div class="mid"><span class="res ${resClass}">${res}</span>
        <span class="sub"> &middot; ${g.plies} plies &middot; ${g.bits} bits</span></div>
      <div class="elo">~${g.elo}</div></div>`;
  }).join("");
  const more = games.length>600 ? `<div class="empty">Showing first 600. Narrow the filters to see others.</div>` : "";
  el("list").innerHTML = frag+more;
  el("list").querySelectorAll(".row").forEach(r=>{
    r.onclick=()=>openGame(GAMES.find(g=>g.id===+r.dataset.id));
  });
}

// ---- wire up ----
function init(){
  el("hmeta").innerHTML = `Source: <b>${VIDEO.title||"?"}</b> &middot; `
    + `${(VIDEO.original_bytes||0).toLocaleString()} bytes &middot; `
    + `${GAMES.length.toLocaleString()} games &middot; codec ${VIDEO.codec_used||"?"}`;
  const elos=GAMES.map(g=>g.elo), plies=GAMES.map(g=>g.plies);
  el("fElo").max = Math.max(...elos); el("fElo").value=0;
  el("fPly").max = Math.max(...plies); el("fPly").value=0;
  const sync=()=>{ el("eloV").textContent=el("fElo").value; el("plyV").textContent=el("fPly").value; };
  ["q","fResult","sort","fElo","fPly","fBlund","fBits"].forEach(id=>{
    el(id).addEventListener("input",()=>{sync();applyFilters();});
  });
  el("reset").onclick=()=>{ ["q"].forEach(i=>el(i).value="");
    el("fResult").value="";el("sort").value="idx";el("fElo").value=0;el("fPly").value=0;
    el("fBlund").value="";el("fBits").value="0";sync();applyFilters(); };
  document.addEventListener("keydown",e=>{ if(!cur)return;
    if(e.key==="ArrowRight")go(ply+1); if(e.key==="ArrowLeft")go(ply-1); });
  sync(); applyFilters();
}
init();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    db = sys.argv[1] if len(sys.argv) > 1 else "chessvault.db"
    out = sys.argv[2] if len(sys.argv) > 2 else "viewer.html"
    build(db, out)
