# ==========================================
# GALAXY WHEEL WEBSITE + DISCORD OAUTH
# ADD THIS BEFORE THE RUN SECTION
# ==========================================

import secrets
import json
import urllib.parse
import urllib.request
import urllib.error
from flask import request, redirect, session, jsonify, render_template_string
import os

DISCORD_CLIENT_ID = os.getenv("DISCORD_CLIENT_ID")
DISCORD_CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET")
DISCORD_REDIRECT_URI = os.getenv(
    "DISCORD_REDIRECT_URI",
    "https://galaxybot-xqhu.onrender.com/auth/discord/callback"
)
SESSION_SECRET = os.getenv("SESSION_SECRET")
GUILD_ID = 1584179492463710230

app.secret_key = SESSION_SECRET or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax"
)

WIN_CHANCES = {
    "VOUCHED": 40,
    "NOTIFICATIONS": 40,
    "TICKET SUPPORT": 40,
    "JUNIOR MM": 35,
    "SENIOR MM": 30,
    "HEAD MM": 25,
    "HEAD ADMIN": 20,
    "MODERATOR": 15,
    "CO OWNER": 10,
}

with db_connect() as db:
    db.execute("""
        CREATE TABLE IF NOT EXISTS spin_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            outcome TEXT NOT NULL,
            old_rank TEXT,
            new_rank TEXT,
            selected_role TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)


def discord_api(url, token=None, data=None):
    headers = {
        "User-Agent": "GalaxyBot/1.0",
    }

    if token:
        headers["Authorization"] = f"Bearer {token}"

    body = None

    if data is not None:
        body = urllib.parse.urlencode(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"

    req = urllib.request.Request(
        url,
        data=body,
        headers=headers
    )

    with urllib.request.urlopen(req, timeout=15) as response:
        return json.loads(response.read().decode())


def get_rank(member):
    ranks = get_member_rank_roles(member)

    if len(ranks) != 1:
        return None

    return ranks[0]


async def change_member_rank_for_wheel(member, selected_role_id, won):
    guild = bot.get_guild(GUILD_ID)

    if guild is None:
        raise RuntimeError("Galaxy server not found.")

    if not guild.me.guild_permissions.manage_roles:
        raise RuntimeError("Bot needs Manage Roles permission.")

    current = get_member_rank_roles(member)

    if len(current) != 1:
        raise RuntimeError("You must have exactly one Galaxy rank.")

    old_name, old_id, old_index = current[0]
    old_role = guild.get_role(old_id)

    if old_role is None or old_role >= guild.me.top_role:
        raise RuntimeError("Bot role must be above your current rank.")

    if won:
        selected = next(
            (
                (name, rid)
                for name, rid in RANK_ROLES
                if rid == selected_role_id
            ),
            None
        )

        if selected is None:
            raise RuntimeError("Invalid selected role.")

        new_name, new_id = selected
        new_role = guild.get_role(new_id)

        if new_role is None or new_role >= guild.me.top_role:
            raise RuntimeError("Bot role must be above the selected rank.")

        if old_role.id != new_role.id:
            await member.remove_roles(
                old_role,
                reason="Galaxy wheel win"
            )
            await member.add_roles(
                new_role,
                reason="Galaxy wheel win"
            )

    else:
        new_index = max(0, old_index - 1)
        new_name, new_id = RANK_ROLES[new_index]
        new_role = guild.get_role(new_id)

        if new_role is None or new_role >= guild.me.top_role:
            raise RuntimeError("Bot role must be above the demotion rank.")

        if old_role.id != new_role.id:
            await member.remove_roles(
                old_role,
                reason="Galaxy wheel loss"
            )
            await member.add_roles(
                new_role,
                reason="Galaxy wheel loss"
            )

    return old_name, new_name


def run_discord_task(coro):
    if not bot.is_ready():
        raise RuntimeError("GalaxyBot is not ready.")

    future = asyncio.run_coroutine_threadsafe(coro, bot.loop)
    return future.result(timeout=25)


WHEEL_PAGE = r"""
<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Galaxy Wheel</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#080711;color:white;font-family:Arial,sans-serif}
header{padding:22px;text-align:center;font-size:25px;font-weight:bold;color:#c6a5ff}
main{max-width:950px;margin:25px auto;padding:20px}
.panel{background:#151222;border:1px solid #38275c;border-radius:18px;padding:25px}
button,select{padding:13px 18px;border:0;border-radius:9px;font-size:15px}
button{background:#8c50e8;color:white;cursor:pointer;font-weight:bold}
button:disabled{opacity:.5;cursor:not-allowed}
select{background:#241a38;color:white;width:100%;margin:10px 0}
.layout{display:grid;grid-template-columns:1fr 1fr;gap:30px;align-items:center}
#wheel{width:100%;max-width:400px;aspect-ratio:1;border-radius:50%;border:8px solid #a77aff;box-shadow:0 0 35px #7540c9}
.center{text-align:center}
#status{margin-top:18px;white-space:pre-wrap;color:#d8c3ff}
.history{margin-top:25px}
.history div{padding:12px;border-bottom:1px solid #38275c}
a{color:#c6a5ff}
@media(max-width:700px){.layout{grid-template-columns:1fr}}
</style>
</head>
<body>
<header>🌌 GALAXY RANK WHEEL</header>
<main>
<div class="panel">
<div id="login" class="center">
<p>Login with Discord to use the Galaxy wheel.</p>
<button onclick="location.href='/login'">Login with Discord</button>
</div>
<div id="game" style="display:none">
<p id="welcome"></p>
<div class="layout">
<div class="center">
<canvas id="wheel" width="500" height="500"></canvas>
<p id="status">Choose a rank and spin.</p>
</div>
<div>
<h2>Choose your winning rank</h2>
<select id="role"></select>
<p id="chance"></p>
<button id="spin" onclick="spin()">SPIN THE WHEEL</button>
<p><button onclick="location.href='/logout'">Logout</button></p>
</div>
</div>
<div class="history">
<h2>Recent spins</h2>
<div id="history">Loading...</div>
</div>
</div>
</div>
</main>
<script>
let user=null;
let spinning=false;
const roles=[];
const canvas=document.getElementById("wheel");
const ctx=canvas.getContext("2d");
const names=[
"VOUCHED","NOTIFICATIONS","TICKET SUPPORT","JUNIOR MM",
"SENIOR MM","HEAD MM","HEAD ADMIN","MODERATOR","CO OWNER"
];
function drawWheel(rotation=0){
 const cx=250,cy=250,r=235;
 const step=Math.PI*2/names.length;
 ctx.clearRect(0,0,500,500);
 names.forEach((name,i)=>{
  const start=rotation+i*step;
  const end=start+step;
  ctx.beginPath();
  ctx.moveTo(cx,cy);
  ctx.arc(cx,cy,r,start,end);
  ctx.closePath();
  ctx.fillStyle=i===0?"#7541b5":i%2?"#171020":"#302044";
  ctx.fill();
  ctx.strokeStyle="#a77aff";
  ctx.lineWidth=2;
  ctx.stroke();
  ctx.save();
  ctx.translate(cx,cy);
  ctx.rotate(start+step/2);
  ctx.fillStyle="white";
  ctx.font="bold 13px Arial";
  ctx.textAlign="right";
  ctx.fillText(name,205,5);
  ctx.restore();
 });
 ctx.beginPath();
 ctx.moveTo(250,0);
 ctx.lineTo(232,35);
 ctx.lineTo(268,35);
 ctx.closePath();
 ctx.fillStyle="#d5b6ff";
 ctx.fill();
 ctx.beginPath();
 ctx.arc(cx,cy,35,0,Math.PI*2);
 ctx.fillStyle="#8c50e8";
 ctx.fill();
 ctx.fillStyle="white";
 ctx.font="bold 14px Arial";
 ctx.textAlign="center";
 ctx.fillText("GALAXY",250,255);
}
drawWheel();

async function loadMe(){
 const response=await fetch("/api/me");
 const data=await response.json();
 if(!data.logged_in)return;
 user=data;
 document.getElementById("login").style.display="none";
 document.getElementById("game").style.display="block";
 document.getElementById("welcome").textContent="Welcome, "+data.username+"!";
 if(data.blocked){
  document.getElementById("status").textContent="Client role members cannot spin.";
  document.getElementById("spin").disabled=true;
  return;
 }
 if(!data.rank){
  document.getElementById("status").textContent="You need exactly one Galaxy rank to spin.";
  document.getElementById("spin").disabled=true;
  return;
 }
 const select=document.getElementById("role");
 data.roles.forEach(role=>{
  const option=document.createElement("option");
  option.value=role.id;
  option.textContent=role.name;
  select.appendChild(option);
 });
 updateChance();
 select.addEventListener("change",updateChance);
 loadHistory();
}
function updateChance(){
 const selected=document.getElementById("role").value;
 const role=user.roles.find(x=>String(x.id)===String(selected));
 document.getElementById("chance").textContent=
  "Your current rank: "+user.rank+" | Win chance: "+(role?role.chance:0)+"%";
}
async function spin(){
 if(spinning)return;
 spinning=true;
 const button=document.getElementById("spin");
 button.disabled=true;
 document.getElementById("status").textContent="Spinning...";
 const selected=document.getElementById("role").value;
 try{
  const response=await fetch("/api/spin",{
   method:"POST",
   headers:{"Content-Type":"application/json"},
   body:JSON.stringify({role_id:selected,csrf:user.csrf})
  });
  const result=await response.json();
  if(!response.ok)throw new Error(result.error||"Spin failed.");
  let rotation=0;
  const duration=3500;
  const start=performance.now();
  function animate(now){
   const progress=Math.min((now-start)/duration,1);
   const eased=1-Math.pow(1-progress,4);
   rotation=eased*Math.PI*14;
   drawWheel(rotation);
   if(progress<1)requestAnimationFrame(animate);
   else{
    document.getElementById("status").textContent=
     result.outcome==="WIN"
     ?"🎉 YOU WON! You received "+result.new_rank+"!"
     :"💔 YOU LOST! You were demoted to "+result.new_rank+".";
    loadMe();
    loadHistory();
    spinning=false;
    button.disabled=false;
   }
  }
  requestAnimationFrame(animate);
 }catch(error){
  document.getElementById("status").textContent=error.message;
  spinning=false;
  button.disabled=false;
 }
}
async function loadHistory(){
 const response=await fetch("/api/history");
 const data=await response.json();
 const target=document.getElementById("history");
 target.innerHTML="";
 if(!data.history.length){target.textContent="No spins yet.";return;}
 data.history.forEach(item=>{
  const div=document.createElement("div");
  div.textContent=item.username+" — "+item.outcome+" — "+item.old_rank+" → "+item.new_rank+" — "+item.created_at;
  target.appendChild(div);
 });
}
loadMe();
</script>
</body>
</html>
"""


@app.route("/")
def home():
    return render_template_string(WHEEL_PAGE)


@app.route("/login")
def login():
    if not DISCORD_CLIENT_ID or not DISCORD_CLIENT_SECRET:
        return "Discord OAuth environment variables are missing.", 500

    state = secrets.token_urlsafe(32)
    session["oauth_state"] = state

    params = {
        "client_id": DISCORD_CLIENT_ID,
        "redirect_uri": DISCORD_REDIRECT_URI,
        "response_type": "code",
        "scope": "identify",
        "state": state
    }

    return redirect(
        "https://discord.com/oauth2/authorize?"
        + urllib.parse.urlencode(params)
    )


@app.route("/auth/discord/callback")
def discord_callback():
    code = request.args.get("code")
    state = request.args.get("state")

    if not code or not state or state != session.pop("oauth_state", None):
        return "Invalid OAuth state. Please log in again.", 400

    try:
        token_data = discord_api(
            "https://discord.com/api/oauth2/token",
            data={
                "client_id": DISCORD_CLIENT_ID,
                "client_secret": DISCORD_CLIENT_SECRET,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": DISCORD_REDIRECT_URI
            }
        )

        access_token = token_data["access_token"]

        user_data_discord = discord_api(
            "https://discord.com/api/users/@me",
            token=access_token
        )

        session["user_id"] = int(user_data_discord["id"])
        session["username"] = (
            user_data_discord["global_name"]
            or user_data_discord["username"]
        )

        session["csrf"] = secrets.token_urlsafe(32)

        return redirect("/")

    except Exception as error:
        print("OAuth error:", error)
        return "Discord login failed. Please try again.", 500


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")


@app.route("/api/me")
def api_me():
    if not session.get("user_id"):
        return jsonify({"logged_in": False})

    try:
        member = run_discord_task(
            bot.get_guild(GUILD_ID).fetch_member(session["user_id"])
        )

        blocked = (
            CLIENT_ROLE_ID != 0
            and any(role.id == CLIENT_ROLE_ID for role in member.roles)
        )

        ranks = get_member_rank_roles(member)

        if len(ranks) == 1:
            current_rank = ranks[0][0]
        else:
            current_rank = None

        roles = [
            {
                "name": name,
                "id": role_id,
                "chance": WIN_CHANCES[name]
            }
            for name, role_id in RANK_ROLES
        ]

        return jsonify({
            "logged_in": True,
            "username": session.get("username"),
            "rank": current_rank,
            "blocked": blocked,
            "roles": roles,
            "csrf": session["csrf"]
        })

    except Exception as error:
        print("API me error:", error)
        return jsonify({"error": "Could not verify your server membership."}), 500


@app.route("/api/spin", methods=["POST"])
def api_spin():
    if not session.get("user_id"):
        return jsonify({"error": "Please log in first."}), 401

    data = request.get_json(silent=True) or {}

    if data.get("csrf") != session.get("csrf"):
        return jsonify({"error": "Invalid request token. Refresh the page."}), 403

    try:
        selected_id = int(data.get("role_id", 0))
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid selected role."}), 400

    selected = next(
        (
            (name, role_id)
            for name, role_id in RANK_ROLES
            if role_id == selected_id
        ),
        None
    )

    if selected is None:
        return jsonify({"error": "That role cannot be selected."}), 400

    guild = bot.get_guild(GUILD_ID)

    if guild is None:
        return jsonify({"error": "Galaxy server is unavailable."}), 503

    try:
        member = run_discord_task(
            guild.fetch_member(session["user_id"])
        )

        if member.bot:
            return jsonify({"error": "Bots cannot spin."}), 403

        if CLIENT_ROLE_ID and any(
            role.id == CLIENT_ROLE_ID for role in member.roles
        ):
            return jsonify({"error": "Client role members cannot spin."}), 403

        ranks = get_member_rank_roles(member)

        if len(ranks) != 1:
            return jsonify({
                "error": "You must have exactly one Galaxy rank to spin."
            }), 403

        old_rank, old_id, old_index = ranks[0]
        chance = WIN_CHANCES[old_rank]
        won = random.randint(1, 100) <= chance

        old_name, new_name = run_discord_task(
            change_member_rank_for_wheel(
                member,
                selected_id,
                won
            )
        )

        outcome = "WIN" if won else "LOSS"
        timestamp = datetime.now(timezone.utc).isoformat()

        with db_connect() as db:
            db.execute(
                """
                INSERT INTO spin_history
                (user_id, username, outcome, old_rank, new_rank,
                 selected_role, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    member.id,
                    str(member),
                    outcome,
                    old_name,
                    new_name,
                    selected[0],
                    timestamp
                )
            )

        try:
            run_discord_task(
                send_log(
                    guild,
                    f"🎡 **GALAXY WHEEL RESULT**\n"
                    f"Member: {member.mention}\n"
                    f"Outcome: **{outcome}**\n"
                    f"Win chance: **{chance}%**\n"
                    f"Selected role: **{selected[0]}**\n"
                    f"Previous rank: **{old_name}**\n"
                    f"New rank: **{new_name}**"
                )
            )
        except Exception as log_error:
            print("Wheel log error:", log_error)

        return jsonify({
            "outcome": outcome,
            "old_rank": old_name,
            "new_rank": new_name,
            "selected_role": selected[0],
            "chance": chance
        })

    except Exception as error:
        print("Wheel spin error:", error)
        return jsonify({"error": str(error)}), 500


@app.route("/api/history")
def api_history():
    if not session.get("user_id"):
        return jsonify({"history": []}), 401

    with db_connect() as db:
        rows = db.execute(
            """
            SELECT username, outcome, old_rank, new_rank, created_at
            FROM spin_history
            WHERE user_id=?
            ORDER BY id DESC
            LIMIT 15
            """,
            (session["user_id"],)
        ).fetchall()

    return jsonify({
        "history": [
            {
                "username": row[0],
                "outcome": row[1],
                "old_rank": row[2],
                "new_rank": row[3],
                "created_at": row[4][:19].replace("T", " ")
            }
            for row in rows
        ]
    })


# ==========================================
# RUN
# ==========================================

if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN environment variable is missing!")

if not DISCORD_CLIENT_ID or not DISCORD_CLIENT_SECRET:
    print("WARNING: Discord OAuth credentials are not configured.")

threading.Thread(
    target=lambda: app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8080")),
        use_reloader=False
    ),
    daemon=True
).start()

bot.run(TOKEN)
