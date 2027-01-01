import os
import asyncio
import threading
import re
import sqlite3
import random
import aiohttp
import io
from datetime import datetime, timezone

try:
    from PIL import Image, ImageDraw, ImageFont, ImageFilter
except ImportError:
    Image = ImageDraw = ImageFont = ImageFilter = None

import discord
from discord.ext import commands, tasks
from datetime import timedelta
from flask import Flask

# ==========================================
# GALAXY CONFIGURATION
# ==========================================

TOKEN = os.getenv("DISCORD_TOKEN")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
CLIENT_ROLE_ID = int(os.getenv("CLIENT_ROLE_ID", "0"))
LOG_CHANNEL_ID = int(os.getenv("LOG_CHANNEL_ID", "0"))
VOUCH_CHANNEL_ID = int(os.getenv("VOUCH_CHANNEL_ID", "0"))
MM_FEE_INFO = os.getenv("MM_FEE_INFO", "Galaxy middleman fees may be paid using Blox Fruits items/currency, Robux, or another item/payment agreed with staff. The exact fee depends on the trade. Open a Middleman ticket and confirm the amount and payment method with your assigned middleman before sending anything.")

MM_PANEL_CHANNEL_ID = int(os.getenv("MM_PANEL_CHANNEL_ID", "0"))
SUPPORT_PANEL_CHANNEL_ID = int(os.getenv("SUPPORT_PANEL_CHANNEL_ID", "0"))
MM_CATEGORY_ID = int(os.getenv("MM_CATEGORY_ID", "0"))
SUPPORT_CATEGORY_ID = int(os.getenv("SUPPORT_CATEGORY_ID", "0"))
TICKET_CLAIM_CHANNEL_ID = int(os.getenv("TICKET_CLAIM_CHANNEL_ID", "1585013186850062428"))

MEMBER_ROLE_ID = 1584192764655050812
UNVERIFIED_ROLE_ID = 1584192813434802257
VERIFY_CHANNEL_ID = 1585265147772145855

MUTED_ROLE_ID = 1584192907185889442

CLAIM_ROLE_IDS = {
    int(x.strip()) for x in os.getenv("CLAIM_ROLE_IDS", "").split(",")
    if x.strip().isdigit()
}

# ==========================================
# GALAXY MODERATION ROLE PERMISSIONS
# ==========================================

GALAXY_OWNER_ROLE_ID = 1584185499759943730
CO_OWNER_ROLE_ID = 1584190238866018334
FOUNDER_ROLE_ID = 1587785890355478619
MODERATOR_ROLE_ID = 1584192496857260062
DOA_ROLE_ID = 1587784794492895253
HEAD_ADMIN_ROLE_ID = 1584190621470429234
ADMIN_ROLE_ID = 1587784181814136893
SPLIT_MANAGER_ROLE_ID = 1587785016640016445

# These roles can ban, unban, mute, and unmute.
BAN_ROLE_IDS = {
    GALAXY_OWNER_ROLE_ID,
    CO_OWNER_ROLE_ID,
    FOUNDER_ROLE_ID,
    MODERATOR_ROLE_ID,
    DOA_ROLE_ID,
    HEAD_ADMIN_ROLE_ID,
}

# These roles can mute and unmute. Ban roles are included automatically.
MUTE_ROLE_IDS = BAN_ROLE_IDS | {
    ADMIN_ROLE_ID,
    SPLIT_MANAGER_ROLE_ID,
}


def has_galaxy_role(member, role_ids):
    return (
        (OWNER_ID != 0 and member.id == OWNER_ID)
        or any(role.id in role_ids for role in getattr(member, "roles", []))
    )


def can_ban(member):
    return has_galaxy_role(member, BAN_ROLE_IDS)


def can_mute(member):
    return has_galaxy_role(member, MUTE_ROLE_IDS)

DB_PATH = os.getenv("GALAXY_DB_PATH", "galaxy.sqlite3")

# ==========================================
# KEEP-ALIVE WEB SERVER
# ==========================================

app = Flask(__name__)

@app.route("/")
def home():
    return "GalaxyBot is online!"

def run_flask():
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8080")))

# ==========================================
# DATABASE
# ==========================================

def db_connect():
    db = sqlite3.connect(DB_PATH)
    db.execute("PRAGMA journal_mode=WAL")
    return db

def init_database():
    with db_connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS giveaways (
            message_id INTEGER PRIMARY KEY, channel_id INTEGER NOT NULL,
            guild_id INTEGER NOT NULL, prize TEXT NOT NULL, host_id INTEGER NOT NULL,
            ended INTEGER NOT NULL DEFAULT 0, winner_id INTEGER, created_at TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS giveaway_entries (
            message_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
            PRIMARY KEY(message_id, user_id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS galaxy_users (
            user_id INTEGER PRIMARY KEY, xp INTEGER DEFAULT 0, coins INTEGER DEFAULT 0,
            last_daily TEXT, streak INTEGER DEFAULT 0, rep INTEGER DEFAULT 0)""")
        db.execute("""CREATE TABLE IF NOT EXISTS suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, suggestion TEXT,
            created_at TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS ticket_trades (
            channel_id INTEGER PRIMARY KEY, guild_id INTEGER NOT NULL,
            creator_id INTEGER NOT NULL, other_id INTEGER,
            giving TEXT, receiving TEXT, ticket_type TEXT NOT NULL,
            completed INTEGER NOT NULL DEFAULT 0, completed_by INTEGER,
            completion_posted INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS active_mutes (
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            expires_at TEXT NOT NULL,
            PRIMARY KEY(guild_id, user_id)
        )""")

init_database()

def ensure_user(user_id):
    with db_connect() as db:
        db.execute("INSERT OR IGNORE INTO galaxy_users(user_id) VALUES (?)", (user_id,))

def user_data(user_id):
    ensure_user(user_id)
    with db_connect() as db:
        return db.execute(
            "SELECT xp, coins, last_daily, streak, rep FROM galaxy_users WHERE user_id=?",
            (user_id,)
        ).fetchone()

# ==========================================
# DISCORD SETUP
# ==========================================

intents = discord.Intents.default()
intents.members = True
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

active_claims = {}
views_registered = False
giveaway_views_registered = set()
afk_users = {}

def can_claim(member):
    return any(role.id in CLAIM_ROLE_IDS for role in getattr(member, "roles", []))

def can_close(member):
    return can_claim(member) or member.guild_permissions.manage_channels

def is_ticket(channel):
    return isinstance(channel, discord.TextChannel) and bool(
        channel.topic and channel.topic.startswith("GALAXY_TICKET")
    )

def get_ticket_creator(channel):
    if not channel.topic:
        return None
    for part in channel.topic.split("|"):
        if part.strip().startswith("creator="):
            try:
                return int(part.strip().split("=", 1)[1])
            except ValueError:
                pass
    return None


def get_ticket_trade(channel_id):
    with db_connect() as db:
        return db.execute(
            """SELECT guild_id, creator_id, other_id, giving, receiving,
                      ticket_type, completed, completed_by, completion_posted
               FROM ticket_trades WHERE channel_id=?""",
            (channel_id,)
        ).fetchone()


async def find_vouch_channel(guild):
    if VOUCH_CHANNEL_ID:
        channel = guild.get_channel(VOUCH_CHANNEL_ID)
        if isinstance(channel, discord.TextChannel):
            return channel
    for channel in guild.text_channels:
        if channel.name.lower().replace("-", "").replace("_", "") in ("vouch", "vouches"):
            return channel
    return None


async def publish_completed_trade(channel):
    """Publish a factual completed-trade record once, only after staff marks it complete."""
    trade = get_ticket_trade(channel.id)
    if not trade:
        return False, "No saved trade details were found for this ticket."
    guild_id, creator_id, other_id, giving, receiving, ticket_type, completed, completed_by, posted = trade
    if ticket_type != "Middleman":
        return False, "Support tickets do not create trade records."
    if not completed:
        return False, "This ticket was not marked complete. Staff must run `!mmcomplete` first."
    if posted:
        return False, "This completed trade has already been posted."
    vouch_channel = await find_vouch_channel(channel.guild)
    if not vouch_channel:
        return False, "I couldn't find #vouches. Set VOUCH_CHANNEL_ID in Render or create a #vouches channel."
    count = 1
    with db_connect() as db:
        db.execute("UPDATE ticket_trades SET completion_posted=1 WHERE channel_id=? AND completion_posted=0",
                   (channel.id,))
        if db.total_changes == 0:
            return False, "This completed trade has already been posted."
        count = db.execute(
            "SELECT COUNT(*) FROM ticket_trades WHERE completed=1 AND completion_posted=1 AND (creator_id=? OR other_id=?)",
            (creator_id, creator_id)
        ).fetchone()[0]
    embed = discord.Embed(
        title="✅ TRADE COMPLETED",
        description="A Galaxy middleman ticket was marked completed by staff.",
        color=discord.Color.from_rgb(45, 190, 120),
        timestamp=datetime.now(timezone.utc)
    )
    embed.add_field(name="👤 Trader 1", value=f"<@{creator_id}>", inline=True)
    embed.add_field(name="👤 Trader 2", value=f"<@{other_id}>" if other_id else "Not recorded", inline=True)
    embed.add_field(name="🛡️ Marked complete by", value=f"<@{completed_by}>" if completed_by else "Galaxy Staff", inline=False)
    embed.add_field(name="💵 Trade details", value=f"**Giving:** {(giving or 'Not provided')[:900]}\n**Receiving:** {(receiving or 'Not provided')[:900]}", inline=False)
    embed.add_field(name="📊 Completed trade records for ticket creator", value=str(count), inline=False)
    embed.set_footer(text="GALAXY • MIDDLEMAN SERVICES")
    try:
        await vouch_channel.send(embed=embed)
    except discord.HTTPException:
        with db_connect() as db:
            db.execute("UPDATE ticket_trades SET completion_posted=0 WHERE channel_id=?", (channel.id,))
        raise
    return True, f"Completed trade record posted in {vouch_channel.mention}."

async def send_log(guild, message):
    if LOG_CHANNEL_ID:
        channel = guild.get_channel(LOG_CHANNEL_ID)
        if channel:
            await channel.send(message)

def ticket_staff_overwrites(guild):
    overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False)}
    for rid in CLAIM_ROLE_IDS:
        role = guild.get_role(rid)
        if role:
            overwrites[role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
                manage_messages=True
            )
    if guild.me:
        overwrites[guild.me] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True,
            manage_channels=True, manage_messages=True
        )
    return overwrites

async def find_member(guild, value):
    if guild is None:
        return None
    value = value.strip()
    match = re.fullmatch(r"<@!?(\d+)>", value)
    uid = int(match.group(1)) if match else (int(value) if value.isdigit() else None)
    if uid:
        member = guild.get_member(uid)
        if member:
            return member
        try:
            return await guild.fetch_member(uid)
        except (discord.NotFound, discord.HTTPException):
            return None
    for member in guild.members:
        if value.lower() in (member.name.lower(), member.display_name.lower(), str(member).lower()):
            return member
    return None

# ==========================================
# GALAXY AUTOMATIC MUTE EXPIRY
# ==========================================

@tasks.loop(seconds=15)
async def mute_expiry_checker():
    now = datetime.now(timezone.utc).isoformat()

    with db_connect() as db:
        expired = db.execute(
            "SELECT guild_id, user_id FROM active_mutes WHERE expires_at <= ?",
            (now,)
        ).fetchall()

    for guild_id, user_id in expired:
        guild = bot.get_guild(guild_id)

        if guild is None:
            continue

        member = guild.get_member(user_id)

        if member is None:
            try:
                member = await guild.fetch_member(user_id)
            except discord.NotFound:
                with db_connect() as db:
                    db.execute(
                        "DELETE FROM active_mutes WHERE guild_id=? AND user_id=?",
                        (guild_id, user_id)
                    )
                continue
            except discord.HTTPException:
                continue

        muted_role = guild.get_role(MUTED_ROLE_ID)

        if muted_role is None:
            continue

        try:
            if muted_role in member.roles:
                await member.remove_roles(
                    muted_role,
                    reason="Galaxy mute duration expired"
                )

            with db_connect() as db:
                db.execute(
                    "DELETE FROM active_mutes WHERE guild_id=? AND user_id=?",
                    (guild_id, user_id)
                )

        except discord.HTTPException:
            continue


@mute_expiry_checker.before_loop
async def before_mute_expiry_checker():
    await bot.wait_until_ready()

# ==========================================
# VERIFICATION
# ==========================================

class VerifyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Verify", emoji="✅", style=discord.ButtonStyle.success,
        custom_id="galaxy_verify_button"
    )
    async def verify(self, interaction: discord.Interaction, button: discord.ui.Button):
        member = interaction.user
        guild = interaction.guild
        if guild is None or not isinstance(member, discord.Member):
            return await interaction.response.send_message("Use this button inside the server.", ephemeral=True)
        member_role = guild.get_role(MEMBER_ROLE_ID)
        unverified_role = guild.get_role(UNVERIFIED_ROLE_ID)
        if not member_role or not unverified_role:
            return await interaction.response.send_message("Verification roles are missing. Contact staff.", ephemeral=True)
        if member_role in member.roles:
            return await interaction.response.send_message("You're already verified! 🌌", ephemeral=True)
        if unverified_role not in member.roles:
            return await interaction.response.send_message("You don't have the Unverified role.", ephemeral=True)
        try:
            await member.add_roles(member_role, reason="Galaxy verification")
            await member.remove_roles(unverified_role, reason="Galaxy verification")
            await interaction.response.send_message("✅ You're verified! Welcome to Galaxy!", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message("I can't manage these roles. Check my role position and Manage Roles permission.", ephemeral=True)

@bot.listen("on_member_join")
async def assign_unverified(member):
    role = member.guild.get_role(UNVERIFIED_ROLE_ID)
    if role:
        try:
            await member.add_roles(role, reason="New member requires verification")
        except discord.Forbidden:
            print("Could not assign Unverified role. Check bot permissions/role hierarchy.")

@bot.listen("on_ready")
async def post_verification_panel():
    channel = bot.get_channel(VERIFY_CHANNEL_ID)
    if not isinstance(channel, discord.TextChannel):
        print("Verify channel not found. Check VERIFY_CHANNEL_ID.")
        return
    async for message in channel.history(limit=50):
        if message.author == bot.user and message.embeds and message.embeds[0].title == "🌌 GALAXY VERIFICATION":
            return
    embed = discord.Embed(
        title="🌌 GALAXY VERIFICATION",
        description="Welcome to Galaxy!\n\n**Before you have access to the other channels, you must verify.**\n\nPress the button below to become a verified member.",
        color=discord.Color.blurple()
    )
    await channel.send(embed=embed, view=VerifyView())
    print("Verification panel posted.")

# ==========================================
# TICKET EMBEDS AND VIEWS
# ==========================================

def create_ticket_embed(ticket_type, creator, other_member=None, giving=None,
                        receiving=None, seconds=None, claimed_by=None):
    description = (
        "✦ **MIDDLEMAN SERVICES**\nA new trade request has been created."
        if ticket_type == "Middleman"
        else "✦ **SUPPORT CENTER**\nA new support request has been created."
    )
    embed = discord.Embed(title="🌌 GALAXY", description=description, color=discord.Color.blurple())
    if other_member:
        embed.add_field(name="👥 TRADE PARTICIPANTS",
                        value=f"**Trader 1:** {creator.mention}\n**Trader 2:** {other_member.mention}", inline=False)
        embed.add_field(name="📦 WHAT THEY'RE GIVING", value=(giving or "Not provided")[:1024], inline=False)
        embed.add_field(name="🎁 WHAT THEY'RE RECEIVING", value=(receiving or "Not provided")[:1024], inline=False)
    else:
        embed.add_field(name="👤 TICKET CREATOR", value=creator.mention, inline=False)
    if claimed_by:
        status = f"🔒 **Claimed by {claimed_by.mention}**"
    elif seconds is not None:
        status = f"🔒 Claiming is locked for **{seconds} seconds**."
    else:
        status = "🟢 **Ready for an authorized staff member to claim.**"
    embed.add_field(name="🎫 TICKET STATUS", value=status, inline=False)
    embed.set_footer(text="GALAXY • TRUSTED TRADING SERVICES")
    return embed

class TicketView(discord.ui.View):
    def __init__(self, disabled=False):
        super().__init__(timeout=None)
        self.claim.disabled = disabled

    @discord.ui.button(label="Claim Ticket", style=discord.ButtonStyle.primary,
                       emoji="🎫", custom_id="galaxy_claim_ticket")
    async def claim(self, interaction, button):
        if not can_claim(interaction.user):
            return await interaction.response.send_message("❌ You don't have permission to claim tickets.", ephemeral=True)
        match = re.search(r"<#(\d+)>", interaction.message.content or "")
        if not match:
            return await interaction.response.send_message("❌ Original ticket not found.", ephemeral=True)
        ticket_id = int(match.group(1))
        if ticket_id in active_claims:
            return await interaction.response.send_message("❌ This ticket has already been claimed.", ephemeral=True)
        ticket = interaction.guild.get_channel(ticket_id)
        if not ticket:
            return await interaction.response.send_message("❌ Ticket no longer exists.", ephemeral=True)
        active_claims[ticket_id] = interaction.user.id
        button.disabled = True
        button.label = "Ticket Claimed"
        button.style = discord.ButtonStyle.success
        embed = discord.Embed.from_dict(interaction.message.embeds[0].to_dict())
        for i, field in enumerate(embed.fields):
            if field.name == "🎫 TICKET STATUS":
                embed.set_field_at(i, name=field.name, value=f"🔒 **Claimed by {interaction.user.mention}**", inline=False)
                break
        await interaction.response.edit_message(embed=embed, view=self)
        await ticket.send(f"🔒 {interaction.user.mention} has claimed this ticket.")
        await send_log(interaction.guild, f"🎫 {interaction.user.mention} claimed {ticket.mention}")

class TicketCloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Close Ticket", style=discord.ButtonStyle.danger,
                       emoji="🔒", custom_id="galaxy_close_ticket")
    async def close(self, interaction, button):
        if not can_close(interaction.user):
            return await interaction.response.send_message("❌ Only authorized Galaxy staff can close tickets.", ephemeral=True)
        await interaction.response.send_message("🔒 Ticket will close in 5 seconds.")
        await send_log(interaction.guild, f"🔒 Ticket {interaction.channel.name} closed by {interaction.user}")
        posted, message = await publish_completed_trade(interaction.channel)
        if posted:
            await interaction.channel.send(f"📣 {message}")
        elif "not marked complete" in message:
            await interaction.channel.send("ℹ️ No vouch was posted because staff did not mark this trade complete with `!mmcomplete`.")
        await asyncio.sleep(5)
        active_claims.pop(interaction.channel.id, None)
        try:
            await interaction.channel.delete(reason=f"Ticket closed by {interaction.user}")
        except discord.HTTPException:
            pass

async def ticket_countdown(message, ticket_channel, ticket_type, creator,
                           other_member=None, giving=None, receiving=None):
    for seconds in range(10, 0, -1):
        if ticket_channel.id in active_claims:
            return
        embed = create_ticket_embed(ticket_type, creator, other_member, giving, receiving, seconds=seconds)
        try:
            await message.edit(embed=embed, view=TicketView(disabled=True))
        except discord.HTTPException:
            return
        await asyncio.sleep(1)
    if ticket_channel.id not in active_claims:
        embed = create_ticket_embed(ticket_type, creator, other_member, giving, receiving)
        try:
            await message.edit(embed=embed, view=TicketView())
            await ticket_channel.send("🔓 **Claiming is now unlocked! Staff can claim this ticket.**")
        except discord.HTTPException:
            pass

async def create_ticket(interaction, ticket_type, other_member=None, giving=None, receiving=None):
    guild = interaction.guild
    if guild is None:
        return await interaction.response.send_message("Server only.", ephemeral=True)
    category_id = MM_CATEGORY_ID if ticket_type == "Middleman" else SUPPORT_CATEGORY_ID
    category = guild.get_channel(category_id)
    claim_channel = guild.get_channel(TICKET_CLAIM_CHANNEL_ID)
    if not isinstance(category, discord.CategoryChannel):
        return await interaction.response.send_message("❌ Ticket category not found. Check its ID.", ephemeral=True)
    if not isinstance(claim_channel, discord.TextChannel):
        return await interaction.response.send_message("❌ Ticket claim channel not found. Check its ID.", ephemeral=True)
    for existing in category.text_channels:
        if is_ticket(existing) and get_ticket_creator(existing) == interaction.user.id:
            return await interaction.response.send_message(f"❌ You already have a ticket: {existing.mention}", ephemeral=True)
    overwrites = ticket_staff_overwrites(guild)
    overwrites[interaction.user] = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, read_message_history=True,
        attach_files=True, embed_links=True)
    if other_member:
        overwrites[other_member] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True,
            attach_files=True, embed_links=True)
    prefix = "gms" if ticket_type == "Middleman" else "support"
    await interaction.response.defer(ephemeral=True)
    ticket = await guild.create_text_channel(
        name=f"{prefix}-{interaction.user.name}".lower().replace(" ", "-")[:90],
        category=category, overwrites=overwrites,
        topic=f"GALAXY_TICKET | type={ticket_type} | creator={interaction.user.id}")
    with db_connect() as db:
        db.execute(
            """INSERT OR REPLACE INTO ticket_trades
               (channel_id, guild_id, creator_id, other_id, giving, receiving, ticket_type, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (ticket.id, guild.id, interaction.user.id, other_member.id if other_member else None,
             giving, receiving, ticket_type, datetime.now(timezone.utc).isoformat())
        )
    await interaction.followup.send(f"✅ Ticket created: {ticket.mention}", ephemeral=True)
    embed = create_ticket_embed(ticket_type, interaction.user, other_member, giving, receiving, seconds=10)
    mentions = interaction.user.mention + (f" {other_member.mention}" if other_member else "")
    await ticket.send(content=mentions, embed=embed, view=TicketCloseView())
    notice = await claim_channel.send(
        content=f"🎫 **NEW {ticket_type.upper()} TICKET**\nTicket: {ticket.mention}\nCreated by: {interaction.user.mention}",
        embed=embed, view=TicketView(disabled=True))
    asyncio.create_task(ticket_countdown(notice, ticket, ticket_type, interaction.user, other_member, giving, receiving))
    await send_log(guild, f"📩 New {ticket_type} ticket: {ticket.mention} | {interaction.user.mention}")

class MiddlemanModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Galaxy Middleman Request", timeout=300)
        self.other_user = discord.ui.TextInput(label="Other Trader", placeholder="Enter @mention or user ID", max_length=100)
        self.giving = discord.ui.TextInput(label="What are you giving?", style=discord.TextStyle.paragraph, max_length=1000)
        self.receiving = discord.ui.TextInput(label="What are you getting?", style=discord.TextStyle.paragraph, max_length=1000)
        self.add_item(self.other_user)
        self.add_item(self.giving)
        self.add_item(self.receiving)

    async def on_submit(self, interaction):
        other = await find_member(interaction.guild, self.other_user.value)
        if not other:
            return await interaction.response.send_message("❌ User not found. Try their mention or ID.", ephemeral=True)
        if other.id == interaction.user.id or other.bot:
            return await interaction.response.send_message("❌ Choose another human member.", ephemeral=True)
        await create_ticket(interaction, "Middleman", other, self.giving.value, self.receiving.value)

class MiddlemanPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Request Middleman", style=discord.ButtonStyle.primary,
                       emoji="🤝", custom_id="galaxy_middleman_panel")
    async def open_mm(self, interaction, button):
        await interaction.response.send_modal(MiddlemanModal())

class SupportPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Open Support Ticket", style=discord.ButtonStyle.primary,
                       emoji="🎧", custom_id="galaxy_support_panel")
    async def open_support(self, interaction, button):
        await create_ticket(interaction, "Support")

# ==========================================
# GIVEAWAYS
# ==========================================

def giveaway_embed(prize, host_id, count, ended=False, winner_id=None):
    embed = discord.Embed(
        title="🌌 GALAXY GIVEAWAY",
        description=f"**Prize:** {prize}\n\n**Hosted by:** <@{host_id}>\n**Entries:** {count}\n\n" +
                    ("🏁 **GIVEAWAY ENDED**" if ended else "Press **Enter Giveaway** to join!"),
        color=discord.Color.from_rgb(125, 75, 220))
    if winner_id:
        embed.add_field(name="🏆 Winner", value=f"<@{winner_id}>", inline=False)
    embed.set_footer(text="GALAXY • GOOD LUCK!")
    return embed

class GiveawayView(discord.ui.View):
    def __init__(self, message_id):
        super().__init__(timeout=None)
        self.message_id = int(message_id)
        self.enter.custom_id = f"galaxy_giveaway_enter:{self.message_id}"
        self.leave.custom_id = f"galaxy_giveaway_leave:{self.message_id}"

    async def update(self, interaction, entering):
        with db_connect() as db:
            row = db.execute("SELECT prize, host_id, ended FROM giveaways WHERE message_id=?", (self.message_id,)).fetchone()
            if not row or row[2]:
                return await interaction.response.send_message("This giveaway has ended.", ephemeral=True)
            if entering:
                db.execute("INSERT OR IGNORE INTO giveaway_entries VALUES (?, ?)", (self.message_id, interaction.user.id))
            else:
                db.execute("DELETE FROM giveaway_entries WHERE message_id=? AND user_id=?", (self.message_id, interaction.user.id))
            count = db.execute("SELECT COUNT(*) FROM giveaway_entries WHERE message_id=?", (self.message_id,)).fetchone()[0]
        await interaction.response.edit_message(embed=giveaway_embed(row[0], row[1], count), view=self)

    @discord.ui.button(label="Enter Giveaway", style=discord.ButtonStyle.success, emoji="🎉")
    async def enter(self, interaction, button):
        await self.update(interaction, True)

    @discord.ui.button(label="Leave Giveaway", style=discord.ButtonStyle.secondary, emoji="↩️")
    async def leave(self, interaction, button):
        await self.update(interaction, False)

async def finish_giveaway(channel, message, row):
    message_id, prize, host_id = row
    with db_connect() as db:
        entrants = [x[0] for x in db.execute("SELECT user_id FROM giveaway_entries WHERE message_id=?", (message_id,)).fetchall()]
        winner = random.choice(entrants) if entrants else None
        db.execute("UPDATE giveaways SET ended=1, winner_id=? WHERE message_id=?", (winner, message_id))
    await message.edit(embed=giveaway_embed(prize, host_id, len(entrants), True, winner), view=None)
    if winner:
        await channel.send(f"🎉 Congratulations <@{winner}>! You won **{prize}**!")
        await send_log(channel.guild, f"🎉 Giveaway winner: <@{winner}> — **{prize}**")
    else:
        await channel.send(f"Giveaway for **{prize}** ended with no entries.")

@bot.command()
async def giveaway(ctx, *, prize=None):
    if not can_claim(ctx.author):
        return await ctx.send("❌ Only authorized staff can start giveaways.")
    if not prize:
        return await ctx.send("Usage: `!giveaway any prize`")
    prize = prize.strip()[:200]
    msg = await ctx.send(embed=giveaway_embed(prize, ctx.author.id, 0))
    with db_connect() as db:
        db.execute("INSERT INTO giveaways(message_id, channel_id, guild_id, prize, host_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                   (msg.id, ctx.channel.id, ctx.guild.id, prize, ctx.author.id, datetime.now(timezone.utc).isoformat()))
    view = GiveawayView(msg.id)
    await msg.edit(view=view)
    bot.add_view(GiveawayView(msg.id), message_id=msg.id)
    giveaway_views_registered.add(msg.id)

@bot.command()
async def endgiveaway(ctx):
    if not can_claim(ctx.author):
        return await ctx.send("❌ Only authorized staff can end giveaways.")
    with db_connect() as db:
        row = db.execute("SELECT message_id, prize, host_id FROM giveaways WHERE channel_id=? AND ended=0 ORDER BY created_at DESC LIMIT 1", (ctx.channel.id,)).fetchone()
    if not row:
        return await ctx.send("❌ No active giveaway in this channel.")
    try:
        msg = await ctx.channel.fetch_message(row[0])
    except discord.NotFound:
        with db_connect() as db:
            db.execute("UPDATE giveaways SET ended=1 WHERE message_id=?", (row[0],))
        return await ctx.send("❌ Giveaway message not found; marked ended.")
    await finish_giveaway(ctx.channel, msg, row)

# ==========================================
# TICKET AND SERVER COMMANDS
# ==========================================

@bot.command()
async def add(ctx, member: discord.Member = None):
    if not is_ticket(ctx.channel):
        return await ctx.send("❌ This only works inside a Galaxy ticket.")
    if not can_close(ctx.author):
        return await ctx.send("❌ Only staff can add people.")
    if not member:
        return await ctx.send("Usage: `!add @user`")
    if member.bot:
        return await ctx.send("❌ You cannot add a bot.")
    if ctx.channel.overwrites_for(member).view_channel is True:
        return await ctx.send("❌ They already have access.")
    await ctx.channel.set_permissions(member, view_channel=True, send_messages=True,
                                       read_message_history=True, attach_files=True, embed_links=True)
    await ctx.send(f"✅ {member.mention} added to this ticket.")
    await send_log(ctx.guild, f"➕ {member.mention} added to {ctx.channel.mention} by {ctx.author.mention}")

@bot.command()
@commands.has_permissions(administrator=True)
async def galaxysetup(ctx):
    mm = ctx.guild.get_channel(MM_PANEL_CHANNEL_ID)
    support = ctx.guild.get_channel(SUPPORT_PANEL_CHANNEL_ID)
    if not isinstance(mm, discord.TextChannel) or not isinstance(support, discord.TextChannel):
        return await ctx.send("❌ Check your Middleman and Support panel channel IDs.")
    e1 = discord.Embed(title="🌌 GALAXY MIDDLEMAN SERVICES",
        description="Need a trusted middleman for your trade?\nClick below to open a private Middleman ticket.\n\n✦ Professional service\n✦ Dedicated staff\n✦ Private ticket support",
        color=discord.Color.blurple())
    e2 = discord.Embed(title="🌌 GALAXY SUPPORT CENTER",
        description="Need assistance? Open a private support ticket for questions, reports, or server help.",
        color=discord.Color.blurple())
    await mm.send(embed=e1, view=MiddlemanPanel())
    await support.send(embed=e2, view=SupportPanel())
    await ctx.send("✅ Galaxy ticket panels posted!")

@bot.command()
async def ban(ctx, member: discord.Member = None, *, reason="No reason provided"):
    """Ban a member: !ban @user reason"""
    if not can_ban(ctx.author):
        return await ctx.send("❌ You do not have permission to use this command.")
    if member is None:
        return await ctx.send("Usage: `!ban @user reason`")
    if member.id == ctx.author.id:
        return await ctx.send("❌ You cannot ban yourself.")
    if member.id == ctx.guild.owner_id:
        return await ctx.send("❌ You cannot ban the server owner.")
    if member.top_role >= ctx.author.top_role and ctx.author.id != ctx.guild.owner_id:
        return await ctx.send("❌ You cannot ban someone with an equal or higher role than yours.")
    if not ctx.guild.me.guild_permissions.ban_members:
        return await ctx.send("❌ I need the **Ban Members** permission to do that.")
    if member.top_role >= ctx.guild.me.top_role:
        return await ctx.send("❌ My highest role must be above that member's highest role.")

    reason = reason.strip() or "No reason provided"
    try:
        await member.ban(reason=f"Banned by {ctx.author} ({ctx.author.id}): {reason}")
    except discord.Forbidden:
        return await ctx.send("❌ Discord blocked the ban. Check my permissions and role hierarchy.")
    except discord.HTTPException:
        return await ctx.send("❌ The ban failed. Please try again.")

    await ctx.send(f"🔨 **{member}** has been banned.\n**Reason:** {reason}")
    await send_log(ctx.guild, f"🔨 **Member Banned**\n**User:** {member} (`{member.id}`)\n**Moderator:** {ctx.author.mention}\n**Reason:** {reason}")
    
@bot.command()
async def mute(ctx, member: discord.Member = None, *, details=None):
    """Mute a member: !mute @user reason 14h 14m 14s"""

    if not can_mute(ctx.author):
        return await ctx.send("❌ You do not have permission to use this command.")

    if member is None or not details:
        return await ctx.send(
            "Usage: `!mute @user reason 14h 14m 14s`\n"
            "Example: `!mute @user Breaking rules 2h`"
        )

    if member.bot:
        return await ctx.send("❌ You cannot mute a bot.")

    if member.id == ctx.author.id:
        return await ctx.send("❌ You cannot mute yourself.")

    if member.id == ctx.guild.owner_id:
        return await ctx.send("❌ You cannot mute the server owner.")

    if member.top_role >= ctx.author.top_role and ctx.author.id != ctx.guild.owner_id:
        return await ctx.send("❌ You cannot mute someone with an equal or higher role.")

    if member.top_role >= ctx.guild.me.top_role:
        return await ctx.send("❌ My highest role must be above that member's highest role.")

    if not ctx.guild.me.guild_permissions.moderate_members:
        return await ctx.send("❌ I need the **Moderate Members** permission.")

    if not ctx.guild.me.guild_permissions.manage_roles:
        return await ctx.send("❌ I need the **Manage Roles** permission.")

    muted_role = ctx.guild.get_role(MUTED_ROLE_ID)

    if muted_role is None:
        return await ctx.send("❌ I couldn't find the Muted role. Check `MUTED_ROLE_ID`.")

    if muted_role.managed or muted_role >= ctx.guild.me.top_role:
        return await ctx.send("❌ Move the Muted role below my highest role.")

    # Read duration from the end of the details.
    tokens = details.split()
    duration = timedelta()
    duration_found = False
    duration_pattern = re.compile(r"^(\d+)([hms])$", re.IGNORECASE)

    while tokens:
        match = duration_pattern.fullmatch(tokens[-1])
        if not match:
            break

        amount = int(match.group(1))
        unit = match.group(2).lower()

        if unit == "h":
            duration += timedelta(hours=amount)
        elif unit == "m":
            duration += timedelta(minutes=amount)
        elif unit == "s":
            duration += timedelta(seconds=amount)

        duration_found = True
        tokens.pop()

    if not duration_found:
        return await ctx.send(
            "❌ Add a duration at the end, like `14h`, `30m`, or `10s`."
        )

    total_seconds = duration.total_seconds()

    if total_seconds < 1 or total_seconds > 28 * 24 * 60 * 60:
        return await ctx.send("❌ Mute duration must be between 1 second and 28 days.")

    reason = " ".join(tokens).strip() or "No reason provided"
    expires_at = datetime.now(timezone.utc) + duration

    try:
        await member.timeout(
            expires_at,
            reason=f"Muted by {ctx.author} ({ctx.author.id}): {reason}"
        )

        if muted_role not in member.roles:
            await member.add_roles(muted_role, reason=reason)

    except discord.Forbidden:
        return await ctx.send("❌ Discord blocked the mute. Check my permissions and role hierarchy.")
    except discord.HTTPException:
        return await ctx.send("❌ The mute failed. Please try again.")

    with db_connect() as db:
        db.execute(
            """INSERT OR REPLACE INTO active_mutes
            (guild_id, user_id, expires_at)
            VALUES (?, ?, ?)""",
            (ctx.guild.id, member.id, expires_at.isoformat())
        )

    await ctx.send(
        f"🔇 **{member}** has been muted.\n"
        f"**Duration:** {duration}\n"
        f"**Reason:** {reason}"
    )

    await send_log(
        ctx.guild,
        f"🔇 **Member Muted**\n"
        f"**User:** {member} (`{member.id}`)\n"
        f"**Moderator:** {ctx.author.mention}\n"
        f"**Duration:** {duration}\n"
        f"**Reason:** {reason}"
    )

@bot.command()
async def unban(ctx, user_id: str = None, *, reason="No reason provided"):
    """Unban a user by their Discord ID: !unban USER_ID reason"""
    if not can_ban(ctx.author):
        return await ctx.send("❌ You do not have permission to use this command.")
    if not user_id:
        return await ctx.send("Usage: `!unban USER_ID reason`\nExample: `!unban 123456789012345678 Appeal accepted`")

    # Accept a raw ID or a copied Discord user mention.
    user_id = user_id.strip()
    match = re.fullmatch(r"<@!?(\d+)>", user_id)
    if match:
        user_id = match.group(1)
    if not user_id.isdigit():
        return await ctx.send("❌ Please provide a valid Discord user ID or mention.")

    if not ctx.guild.me.guild_permissions.ban_members:
        return await ctx.send("❌ I need the **Ban Members** permission to unban users.")

    user = discord.Object(id=int(user_id))
    reason = reason.strip() or "No reason provided"
    try:
        await ctx.guild.unban(user, reason=f"Unbanned by {ctx.author} ({ctx.author.id}): {reason}")
    except discord.NotFound:
        return await ctx.send("❌ That user is not currently banned from this server.")
    except discord.Forbidden:
        return await ctx.send("❌ Discord blocked the unban. Check my permissions.")
    except discord.HTTPException:
        return await ctx.send("❌ The unban failed. Please try again.")

    await ctx.send(f"✅ User ID `{user_id}` has been unbanned.\n**Reason:** {reason}")
    await send_log(ctx.guild, f"✅ **Member Unbanned**\n**User ID:** `{user_id}`\n**Moderator:** {ctx.author.mention}\n**Reason:** {reason}")


@bot.command()
async def unmute(ctx, member: discord.Member = None, *, reason="No reason provided"):
    """Remove a member's mute: !unmute @user [reason]"""
    if not can_mute(ctx.author):
        return await ctx.send("❌ You do not have permission to use this command.")

    if member is None:
        return await ctx.send("Usage: `!unmute @user [reason]`")

    if member.id == ctx.author.id:
        return await ctx.send("❌ You cannot unmute yourself.")

    if member.id == ctx.guild.owner_id:
        return await ctx.send("❌ You cannot unmute the server owner.")

    if member.top_role >= ctx.author.top_role and ctx.author.id != ctx.guild.owner_id:
        return await ctx.send("❌ You cannot unmute someone with an equal or higher role.")

    if not ctx.guild.me.guild_permissions.moderate_members:
        return await ctx.send("❌ I need the **Moderate Members** permission.")

    muted_role = ctx.guild.get_role(MUTED_ROLE_ID)
    if muted_role and muted_role in member.roles:
        if not ctx.guild.me.guild_permissions.manage_roles:
            return await ctx.send("❌ I need the **Manage Roles** permission to remove the Muted role.")
        if muted_role >= ctx.guild.me.top_role:
            return await ctx.send("❌ Move the Muted role below my highest role.")

    reason = reason.strip() or "No reason provided"

    try:
        # Clear Discord's timeout, if one is active.
        await member.timeout(None, reason=f"Unmuted by {ctx.author} ({ctx.author.id}): {reason}")
        if muted_role and muted_role in member.roles:
            await member.remove_roles(muted_role, reason=f"Unmuted by {ctx.author}: {reason}")
    except discord.Forbidden:
        return await ctx.send("❌ Discord blocked the unmute. Check my permissions and role hierarchy.")
    except discord.HTTPException:
        return await ctx.send("❌ The unmute failed. Please try again.")

    with db_connect() as db:
        db.execute(
            "DELETE FROM active_mutes WHERE guild_id=? AND user_id=?",
            (ctx.guild.id, member.id)
        )

    await ctx.send(f"🔊 **{member}** has been unmuted.\n**Reason:** {reason}")
    await send_log(
        ctx.guild,
        f"🔊 **Member Unmuted**\n**User:** {member} (`{member.id}`)\n"
        f"**Moderator:** {ctx.author.mention}\n**Reason:** {reason}"
    )


@bot.command()
async def close(ctx):
    if not is_ticket(ctx.channel):
        return await ctx.send("❌ This only works inside a ticket.")
    if not can_close(ctx.author):
        return await ctx.send("❌ Only authorized staff can close tickets.")
    await ctx.send("🔒 Closing ticket in 5 seconds...")
    await send_log(ctx.guild, f"🔒 {ctx.channel.name} closed by {ctx.author}")
    posted, message = await publish_completed_trade(ctx.channel)
    if posted:
        await ctx.send(f"📣 {message}")
    elif "not marked complete" in message:
        await ctx.send("ℹ️ No vouch was posted because staff did not mark this trade complete with `!mmcomplete`.")
    await asyncio.sleep(5)
    active_claims.pop(ctx.channel.id, None)
    await ctx.channel.delete(reason=f"Closed by {ctx.author}")

@bot.command()
async def mmcomplete(ctx):
    """Staff marks a middleman trade complete; closing the ticket publishes its record."""
    if not is_ticket(ctx.channel):
        return await ctx.send("❌ Use this inside a Middleman ticket.")
    if not can_close(ctx.author):
        return await ctx.send("❌ Only authorized Galaxy staff can mark trades complete.")
    trade = get_ticket_trade(ctx.channel.id)
    if not trade or trade[5] != "Middleman":
        return await ctx.send("❌ This isn't a saved Middleman trade ticket.")
    if trade[6]:
        return await ctx.send("✅ This trade is already marked complete. Close the ticket to publish its record.")
    with db_connect() as db:
        db.execute("UPDATE ticket_trades SET completed=1, completed_by=? WHERE channel_id=?",
                   (ctx.author.id, ctx.channel.id))
    await ctx.send("✅ **Trade marked complete.** When this ticket is closed, its completed-trade record will be posted in #vouches. Only use this after the trade really finished.")


@bot.command()
async def mminfo(ctx):
    embed = discord.Embed(
        title="🤝 HOW DOES A MIDDLEMAN WORK?",
        description=(
            "A middleman (MM) is a neutral person who helps two traders exchange items more safely.\\n\\n"
            "**1.** Both traders open a Galaxy Middleman ticket and provide the trade details.\\n"
            "**2.** An authorized Galaxy staff member claims the ticket.\\n"
            "**3.** The middleman explains the agreed order and checks that both sides understand it.\\n"
            "**4.** Items are transferred through the agreed process while the middleman coordinates both traders.\\n"
            "**5.** Once both sides have completed their part, staff can mark the trade complete.\\n\\n"
            "Keep the transaction in the ticket, verify staff roles, and save proof of the trade."
        ),
        color=discord.Color.blurple()
    )
    embed.set_footer(text="GALAXY • MIDDLEMAN SERVICES")
    await ctx.send(embed=embed)


@bot.command()
async def mmfee(ctx):
    embed = discord.Embed(
        title="💸 GALAXY MIDDLEMAN FEES",
        description=MM_FEE_INFO[:4000],
        color=discord.Color.blurple()
    )
    embed.add_field(name="Before trading", value="Ask staff to confirm the exact fee in your ticket before sending any items or payment.", inline=False)
    embed.set_footer(text="GALAXY • MIDDLEMAN SERVICES")
    await ctx.send(embed=embed)


class JeffView(discord.ui.View):
    def __init__(self, target):
        super().__init__(timeout=None)
        self.target_id = target.id

    @discord.ui.button(label="JOIN US", style=discord.ButtonStyle.success, emoji="🌌")
    async def join(self, interaction, button):
        if interaction.user.id != self.target_id:
            return await interaction.response.send_message("Only the mentioned member can use this button.", ephemeral=True)
        member = interaction.guild.get_member(self.target_id)
        role = interaction.guild.get_role(CLIENT_ROLE_ID)
        if not member or not role:
            return await interaction.response.send_message("Member or Client role not found.", ephemeral=True)
        if not interaction.guild.me.guild_permissions.manage_roles or role >= interaction.guild.me.top_role:
            return await interaction.response.send_message("Bot needs Manage Roles and a higher role.", ephemeral=True)
        await member.add_roles(role, reason="Joined Galaxy")
        await interaction.response.send_message("✅ Client role added!", ephemeral=True)

    @discord.ui.button(label="LEAVE", style=discord.ButtonStyle.danger, emoji="🚪")
    async def leave(self, interaction, button):
        if interaction.user.id != self.target_id:
            return await interaction.response.send_message("Only the mentioned member can use this button.", ephemeral=True)
        member = interaction.guild.get_member(self.target_id)
        if not member:
            return await interaction.response.send_message("Member not found.", ephemeral=True)
        if not interaction.guild.me.guild_permissions.kick_members or member.top_role >= interaction.guild.me.top_role:
            return await interaction.response.send_message("Bot cannot remove this member. Check permissions and role order.", ephemeral=True)
        await member.kick(reason="Member selected LEAVE on Galaxy invitation")
        await interaction.response.send_message("You have been removed from the server.", ephemeral=True)

@bot.command()
async def jeff(ctx, member: discord.Member = None):
    if not can_claim(ctx.author):
        return await ctx.send("❌ Only authorized staff can use this command.")
    if not member:
        return await ctx.send("Usage: `!jeff @user`")
    channel_ref = f"<#{MM_PANEL_CHANNEL_ID}>" if MM_PANEL_CHANNEL_ID else "request-a-middleman"
    embed = discord.Embed(title="💔 You just got scammed by Jeff...",
        description=f"Every trade done with a Galaxy middleman is protected.\n\nJoin Galaxy's MM Service:\n✔ Trusted staff\n✔ Private trade support\n\n▸・{channel_ref}",
        color=discord.Color.red())
    await ctx.send(embed=embed, view=JeffView(member))

# ==========================================
# FUN COMMANDS + XP / LEVELS / COINS
# ==========================================

GALAXY_FUN_COLOR = discord.Color.from_rgb(119, 79, 220)
GALAXY_FUN_ACCENT = discord.Color.from_rgb(65, 115, 235)

def galaxy_fun_embed(ctx, title, description, color=None):
    """Build the shared Galaxy purple/blue embed used by fun commands."""
    embed = discord.Embed(
        title=f"✦ {title}",
        description=description,
        color=color or GALAXY_FUN_COLOR,
        timestamp=datetime.now(timezone.utc)
    )
    embed.set_author(
        name=f"{ctx.author.display_name} • Galaxy Fun",
        icon_url=ctx.author.display_avatar.url
    )
    embed.set_footer(text="GALAXY  •  FUN ZONE")
    return embed

async def send_galaxy_fun(ctx, title, description, color=None, image_url=None):
    embed = galaxy_fun_embed(ctx, title, description, color)
    if image_url:
        embed.set_image(url=image_url)
    return await ctx.send(embed=embed)

async def get_anime_hug_gif():
    """Fetch a fresh, direct SFW anime hug GIF URL from NekosBest."""
    api_url = "https://nekos.best/api/v2/hug"
    timeout = aiohttp.ClientTimeout(total=12)
    headers = {"User-Agent": "GalaxyBot (https://galaxybot-xqhu.onrender.com)"}

    try:
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.get(api_url) as response:
                if response.status != 200:
                    return None
                data = await response.json(content_type=None)
                results = data.get("results", [])
                if not results:
                    return None
                gif_url = results[0].get("url")
                if isinstance(gif_url, str) and gif_url.startswith("https://") and gif_url.lower().endswith(".gif"):
                    return gif_url
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError):
        return None
    return None

trivia_sessions = {}
guess_sessions = {}

@bot.listen("on_message")
async def galaxy_xp_listener(message):
    if message.author.bot or not message.guild:
        return
    ensure_user(message.author.id)
    with db_connect() as db:
        row = db.execute("SELECT xp FROM galaxy_users WHERE user_id=?", (message.author.id,)).fetchone()
        gained = random.randint(5, 12)
        db.execute("UPDATE galaxy_users SET xp=xp+? WHERE user_id=?", (gained, message.author.id))
    if message.author.id in afk_users:
        reason = afk_users.pop(message.author.id)
        await message.channel.send(f"Welcome back {message.author.mention}! Your AFK status was removed.")
    for mentioned in message.mentions:
        if mentioned.id in afk_users:
            await message.channel.send(f"💤 {mentioned.display_name} is AFK: {afk_users[mentioned.id]}")

@bot.command()
async def hug(ctx, member: discord.Member = None):
    if not member:
        embed = galaxy_fun_embed(ctx, "HUG COMMAND", "Give someone a friendly anime hug!\n\n**Usage:** `!hug @user`", GALAXY_FUN_ACCENT)
        return await ctx.send(embed=embed)
    embed = galaxy_fun_embed(ctx, "ANIME HUG", f"🤗 **{ctx.author.mention}** sends a warm hug to **{member.mention}**!")
    gif_url = await get_anime_hug_gif()
    if gif_url:
        embed.set_image(url=gif_url)
    else:
        embed.description += "\n\n*The anime GIF provider is temporarily unavailable. Please try `!hug` again in a moment!*"
    await ctx.send(embed=embed)



def _ship_font(size, bold=False):
    """Load a dependable Linux/Render font, with Pillow's default as fallback."""
    candidates = (
        ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"]
        if bold else
        ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"]
    )
    for font_path in candidates:
        try:
            return ImageFont.truetype(font_path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _fit_avatar(image_bytes, size):
    """Crop an avatar to a square and give it rounded corners."""
    avatar = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    side = min(avatar.size)
    left = (avatar.width - side) // 2
    top = (avatar.height - side) // 2
    avatar = avatar.crop((left, top, left + side, top + side)).resize(
        (size, size), Image.Resampling.LANCZOS
    )
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=42, fill=255)
    result = Image.new("RGBA", (size, size), (255, 255, 255, 0))
    result.paste(avatar, (0, 0), mask)
    return result


def make_ship_card(first_avatar, second_avatar, first_name, second_name, score):
    """Create a unique shareable ship graphic using both real Discord avatars."""
    if Image is None:
        raise RuntimeError("Pillow is not installed. Add Pillow to requirements.txt.")

    width, height = 1200, 675
    # Soft pink-to-lilac gradient background.
    base = Image.new("RGB", (width, height))
    pixels = base.load()
    for y in range(height):
        for x in range(width):
            t = (x / (width - 1) * 0.55) + (y / (height - 1) * 0.45)
            pixels[x, y] = (
                int(255 - 18 * t),
                int(225 - 36 * t),
                int(241 - 8 * t)
            )
    base = base.convert("RGBA")

    # Soft decorative glow and star specks make each card feel less static.
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-130, -180, 430, 370), fill=(255, 255, 255, 85))
    gd.ellipse((790, 350, 1370, 900), fill=(255, 150, 205, 55))
    glow = glow.filter(ImageFilter.GaussianBlur(55))
    base = Image.alpha_composite(base, glow)
    draw = ImageDraw.Draw(base)
    random.seed()  # Fresh decorative placement for each generated image.
    for _ in range(75):
        x, y = random.randint(25, width - 25), random.randint(25, height - 25)
        r = random.choice([2, 3, 4])
        draw.ellipse((x-r, y-r, x+r, y+r), fill=(255, 255, 255, random.randint(90, 210)))

    # Heading.
    title_font = _ship_font(43, True)
    subtitle_font = _ship_font(21, False)
    draw.text((width // 2, 42), "GALAXY  •  SHIP METER", font=title_font,
              fill=(91, 57, 126), anchor="mt")
    draw.text((width // 2, 99), "A little cosmic compatibility check", font=subtitle_font,
              fill=(132, 91, 143), anchor="mt")

    card_w, card_h, avatar_size = 350, 390, 300
    card_y = 165
    card_positions = [(105, card_y), (745, card_y)]
    names = [first_name[:24], second_name[:24]]
    avatars = [first_avatar, second_avatar]

    for (card_x, y), avatar_bytes, name in zip(card_positions, avatars, names):
        # Shadow, white frame, avatar, and name label.
        shadow = Image.new("RGBA", (card_w + 50, card_h + 50), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.rounded_rectangle((20, 24, card_w + 20, card_h + 24), radius=38,
                             fill=(90, 45, 105, 65))
        shadow = shadow.filter(ImageFilter.GaussianBlur(14))
        base.alpha_composite(shadow, (card_x - 25, y - 15))
        draw = ImageDraw.Draw(base)
        draw.rounded_rectangle((card_x, y, card_x + card_w, y + card_h),
                               radius=36, fill=(255, 255, 255, 245),
                               outline=(255, 255, 255, 255), width=5)
        avatar = _fit_avatar(avatar_bytes, avatar_size)
        base.alpha_composite(avatar, (card_x + 25, y + 24))
        draw = ImageDraw.Draw(base)
        name_font = _ship_font(27, True)
        # Shrink long display names so they stay inside the card.
        while draw.textbbox((0, 0), name, font=name_font)[2] > card_w - 34 and name_font.size > 16:
            name_font = _ship_font(name_font.size - 1, True)
        draw.text((card_x + card_w // 2, y + 342), name, font=name_font,
                  fill=(83, 55, 112), anchor="mm")

    # Heart badge in the middle, layered over the two cards.
    cx, cy = width // 2, 385
    points = []
    for i in range(240):
        t = 2 * 3.141592653589793 * i / 240
        hx = 16 * (pow(__import__("math").sin(t), 3))
        hy = 13 * __import__("math").cos(t) - 5 * __import__("math").cos(2*t) - 2 * __import__("math").cos(3*t) - __import__("math").cos(4*t)
        points.append((cx + hx * 6.2, cy - hy * 6.2))
    draw = ImageDraw.Draw(base)
    draw.polygon([(x + 7, y + 12) for x, y in points], fill=(125, 54, 103, 90))
    draw.polygon(points, fill=(238, 75, 133, 255), outline=(255, 255, 255, 255))
    draw.line(points + [points[0]], fill=(255, 255, 255, 255), width=8, joint="curve")
    percent_font = _ship_font(62, True)
    draw.text((cx, cy - 5), f"{score}%", font=percent_font,
              fill=(255, 255, 255), anchor="mm", stroke_width=1,
              stroke_fill=(220, 65, 125))

    # Footer.
    draw.text((width // 2, 625), "GALAXY  ✦  MADE FOR FUN", font=_ship_font(18, True),
              fill=(128, 87, 145), anchor="mm")
    output = io.BytesIO()
    base.convert("RGB").save(output, format="PNG", optimize=True)
    output.seek(0)
    return output


@bot.command()
async def ship(ctx, first: discord.Member = None, second: discord.Member = None):
    # !ship @user = mentioned user on the left, command author on the right.
    # !ship @user1 @user2 = exactly those two users.
    # !ship alone = author paired with a random eligible member.
    if first is None and second is None:
        first = ctx.author
        possible = [m for m in ctx.guild.members if not m.bot and m.id != first.id]
        if not possible:
            return await send_galaxy_fun(ctx, "SHIP METER",
                "There isn't another eligible member to pair with yet.", GALAXY_FUN_ACCENT)
        second = random.choice(possible)
    elif first is not None and second is None:
        second = ctx.author
    elif first is None and second is not None:
        first = ctx.author

    if first.id == second.id:
        return await send_galaxy_fun(ctx, "SHIP METER",
            "Pick two different people for the ship meter! 💫", GALAXY_FUN_ACCENT)

    score = random.randint(0, 100)
    verdict = (
        "Cosmic soulmates ✨" if score >= 90 else
        "A strong duo 💞" if score >= 70 else
        "Could be a fun team 🌟" if score >= 40 else
        "The stars are undecided 🌙"
    )
    embed = galaxy_fun_embed(
        ctx, "GALAXY SHIP METER",
        f"💞 **{first.display_name}**  ×  **{second.display_name}**\n"
        f"**Compatibility: {score}%**\n*{verdict}*"
    )
    embed.add_field(name="PAIRING", value=f"{first.mention}  +  {second.mention}", inline=False)

    try:
        first_bytes, second_bytes = await asyncio.gather(
            first.display_avatar.replace(size=256, format="png").read(),
            second.display_avatar.replace(size=256, format="png").read()
        )
        image_buffer = await asyncio.to_thread(
            make_ship_card, first_bytes, second_bytes,
            first.display_name, second.display_name, score
        )
        image_file = discord.File(image_buffer, filename="galaxy_ship.png")
        embed.set_image(url="attachment://galaxy_ship.png")
        await ctx.send(embed=embed, file=image_file)
    except Exception as exc:
        print(f"[SHIP IMAGE ERROR] {type(exc).__name__}: {exc}")
        await send_galaxy_fun(
            ctx, "GALAXY SHIP METER",
            f"💞 **{first.display_name}** × **{second.display_name}**\n"
            f"**Compatibility: {score}%**\n*{verdict}*\n\n"
            "The ship picture couldn't be generated. Check that Pillow is installed in Render.",
            GALAXY_FUN_ACCENT
        )


@bot.command(name="8ball")
async def eightball(ctx, *, question=None):
    if not question:
        return await send_galaxy_fun(ctx, "MAGIC 8-BALL", "Ask me something!\n**Usage:** `!8ball will I win?`", GALAXY_FUN_ACCENT)
    answer = random.choice(["Absolutely! 🌟", "The stars say yes.", "Probably!", "Maybe. 👀", "Ask again later. 🌙", "Not looking likely.", "Definitely not!"])
    embed = galaxy_fun_embed(ctx, "MAGIC 8-BALL", f"**Question**\n{question[:900]}\n\n**The Galaxy says...**\n🎱 {answer}")
    await ctx.send(embed=embed)


@bot.command()
async def joke(ctx):
    joke_text = random.choice([
        "Why did the computer get cold? It left its Windows open. 😂",
        "Why was the math book sad? It had too many problems. 😂",
        "I told my bot a joke. It didn't react. Typical. 🤖",
    ])
    await send_galaxy_fun(ctx, "GALAXY COMEDY CLUB", joke_text)


@bot.command()
async def meme(ctx):
    meme_text = random.choice([
        "When the Wi-Fi disconnects: my villain origin story. 😭",
        "Me: one more game. Also me: sees sunrise. 💀",
        "That moment the bot actually works first try. 🥳",
    ])
    await send_galaxy_fun(ctx, "MEME TRANSMISSION", meme_text)


@bot.command()
async def coinflip(ctx):
    result = random.choice(["Heads", "Tails"])
    emoji = "🌕" if result == "Heads" else "🌑"
    await send_galaxy_fun(ctx, "COSMIC COIN FLIP", f"The coin landed on...\n\n{emoji} **{result.upper()}**")


@bot.command()
async def roll(ctx, sides: int = 6):
    if sides < 2 or sides > 1000:
        return await send_galaxy_fun(ctx, "DICE ROLL", "Choose a dice with between **2 and 1,000** sides.", GALAXY_FUN_ACCENT)
    result = random.randint(1, sides)
    await send_galaxy_fun(ctx, "DICE ROLL", f"🎲 You rolled a **{result}** on a **D{sides}**!")


@bot.command()
async def rate(ctx, *, thing=None):
    if not thing:
        return await send_galaxy_fun(ctx, "GALAXY RATING MACHINE", "Tell me what to rate!\n**Usage:** `!rate something`", GALAXY_FUN_ACCENT)
    score = random.randint(0, 100)
    await send_galaxy_fun(ctx, "GALAXY RATING MACHINE", f"**Subject:** {thing[:700]}\n\n⭐ **{score}/100**")


@bot.command()
async def roast(ctx, member: discord.Member = None):
    member = member or ctx.author
    roast_line = random.choice([
        "your Wi-Fi has more commitment than your game strategy. 🔥",
        "even the loading screen is getting impatient. 💀",
        "your aim has its own orbit around the target. 🪐",
        "you bring ' reconnecting...' energy to every lobby. 📡",
    ])
    await send_galaxy_fun(ctx, "FRIENDLY ROAST", f"{member.mention}, {roast_line}\n\n*Just a joke. Galaxy peace treaty remains active.*")


@bot.command()
async def pick(ctx, *, choices=None):
    options = [x.strip() for x in choices.split(",") if x.strip()] if choices else []
    if len(options) < 2:
        return await send_galaxy_fun(ctx, "GALAXY DECIDER", "Give me at least two choices, separated by commas.\n**Example:** `!pick pizza, burgers, tacos`", GALAXY_FUN_ACCENT)
    chosen = random.choice(options)
    embed = galaxy_fun_embed(ctx, "GALAXY DECIDER", f"Out of **{len(options)} choices**, the stars selected...\n\n🌠 **{chosen[:900]}**")
    await ctx.send(embed=embed)


@bot.command()
async def rps(ctx, choice=None):
    options = ["rock", "paper", "scissors"]
    if not choice or choice.lower() not in options:
        return await send_galaxy_fun(ctx, "ROCK • PAPER • SCISSORS", "Choose your move.\n**Usage:** `!rps rock`\nValid moves: rock, paper, scissors.", GALAXY_FUN_ACCENT)
    choice = choice.lower()
    bot_choice = random.choice(options)
    result = "It's a tie! 🤝"
    if (choice, bot_choice) in [("rock", "scissors"), ("paper", "rock"), ("scissors", "paper")]:
        result = "You win! 🏆"
    elif choice != bot_choice:
        result = "I win this round! 🌌"
    embed = galaxy_fun_embed(ctx, "ROCK • PAPER • SCISSORS", f"**You:** {choice.title()}\n**Galaxy Bot:** {bot_choice.title()}\n\n**{result}**")
    await ctx.send(embed=embed)


@bot.command()
async def trivia(ctx):
    question, answer, choices = random.choice([
        ("What is the largest planet?", "jupiter", ["Mars", "Jupiter", "Venus"]),
        ("How many sides does a hexagon have?", "six", ["Five", "Six", "Eight"]),
        ("What is the capital of Japan?", "tokyo", ["Seoul", "Tokyo", "Beijing"]),
        ("Which planet is known as the Red Planet?", "mars", ["Mars", "Neptune", "Mercury"]),
    ])
    trivia_sessions[ctx.author.id] = answer
    embed = galaxy_fun_embed(ctx, "GALAXY TRIVIA", f"🧠 **{question}**\n\n" + "\n".join(f"• {item}" for item in choices) + "\n\nReply using `!answer your-answer`.")
    await ctx.send(embed=embed)


@bot.command()
async def answer(ctx, *, response=None):
    if not response:
        return await send_galaxy_fun(ctx, "TRIVIA ANSWER", "Usage: `!answer your-answer`", GALAXY_FUN_ACCENT)
    correct = trivia_sessions.pop(ctx.author.id, None)
    if correct is None:
        return await send_galaxy_fun(ctx, "TRIVIA ANSWER", "Start a round first with `!trivia`.", GALAXY_FUN_ACCENT)
    if response.strip().lower() == correct:
        await send_galaxy_fun(ctx, "TRIVIA RESULT", f"✅ **Correct, {ctx.author.mention}!** You got it!")
    else:
        await send_galaxy_fun(ctx, "TRIVIA RESULT", f"❌ Not quite! The correct answer was **{correct.title()}**.")


@bot.command()
async def guess(ctx):
    guess_sessions[ctx.author.id] = random.randint(1, 10)
    embed = galaxy_fun_embed(ctx, "NUMBER GUESS", "🔢 I'm thinking of a number from **1 to 10**.\n\nUse `!guessnumber number` to make your guess.\nYou have one shot!")
    await ctx.send(embed=embed)


@bot.command()
async def guessnumber(ctx, number: int = None):
    if number is None:
        return await send_galaxy_fun(ctx, "NUMBER GUESS", "Usage: `!guessnumber 5`", GALAXY_FUN_ACCENT)
    answer_number = guess_sessions.pop(ctx.author.id, None)
    if answer_number is None:
        return await send_galaxy_fun(ctx, "NUMBER GUESS", "Start a round first with `!guess`.", GALAXY_FUN_ACCENT)
    if number == answer_number:
        await send_galaxy_fun(ctx, "NUMBER GUESS", f"🎉 **Correct!** The number was **{answer_number}**.")
    else:
        await send_galaxy_fun(ctx, "NUMBER GUESS", f"Not this time! The number was **{answer_number}**. Try another round!")


@bot.command()
async def wordle(ctx):
    word = random.choice(["GALAXY", "PLANET", "ROCKET", "TICKET"])
    embed = galaxy_fun_embed(ctx, "MINI WORD CHALLENGE", f"🔤 Your Galaxy word is **{word}**!\n\nThis is a quick demo round. Try to remember the word, then challenge a friend to beat your speed.")
    await ctx.send(embed=embed)


@bot.command()
async def afk(ctx, *, reason="AFK"):
    afk_users[ctx.author.id] = reason[:150]
    await ctx.send(f"💤 {ctx.author.mention} is now AFK: {reason[:150]}")

@bot.command()
async def poll(ctx, *, question=None):
    if not question:
        return await send_galaxy_fun(ctx, "GALAXY POLL", "Usage: `!poll Should we host an event?`", GALAXY_FUN_ACCENT)
    embed = galaxy_fun_embed(ctx, "GALAXY COMMUNITY POLL", f"📊 **{question[:3500]}**\n\n👍  Yes\n👎  No")
    embed.set_footer(text="GALAXY  •  CAST YOUR VOTE")
    msg = await ctx.send(embed=embed)
    await msg.add_reaction("👍")
    await msg.add_reaction("👎")

@bot.command()
async def suggest(ctx, *, suggestion=None):
    if not suggestion:
        return await ctx.send("Usage: `!suggest your idea`")
    with db_connect() as db:
        db.execute("INSERT INTO suggestions(user_id, suggestion, created_at) VALUES (?, ?, ?)",
                   (ctx.author.id, suggestion[:1000], datetime.now(timezone.utc).isoformat()))
    await ctx.send("💡 Your suggestion has been saved. Thank you!")

@bot.command()
async def confess(ctx, *, confession=None):
    if not confession:
        return await ctx.send("Usage: `!confess your message`")
    try:
        await ctx.message.delete()
    except discord.HTTPException:
        pass
    await ctx.send(f"🤫 Anonymous-style confession:\n{confession[:1000]}\n\n(Note: this is not guaranteed anonymous.)")

@bot.command()
async def daily(ctx):
    today = datetime.now(timezone.utc).date().isoformat()
    xp, coins, last, streak, rep = user_data(ctx.author.id)
    if last == today:
        return await ctx.send("⏰ You've already claimed today's reward. Come back tomorrow!")
    yesterday = (datetime.now(timezone.utc).date()).fromordinal(datetime.now(timezone.utc).date().toordinal()-1).isoformat()
    streak = streak + 1 if last == yesterday else 1
    reward = 100 + min(streak, 10) * 10
    with db_connect() as db:
        db.execute("UPDATE galaxy_users SET coins=coins+?, last_daily=?, streak=? WHERE user_id=?",
                   (reward, today, streak, ctx.author.id))
    await ctx.send(f"🎁 You received **{reward} Galaxy Coins**! Daily streak: **{streak}**")

@bot.command()
async def level(ctx, member: discord.Member = None):
    member = member or ctx.author
    xp, coins, last, streak, rep = user_data(member.id)
    lvl = int((xp / 100) ** 0.5)
    await ctx.send(f"🌟 **{member.display_name}** — Level **{lvl}** | XP: **{xp}**")

@bot.command()
async def leaderboard(ctx):
    with db_connect() as db:
        rows = db.execute("SELECT user_id, xp FROM galaxy_users ORDER BY xp DESC LIMIT 10").fetchall()
    if not rows:
        return await ctx.send("No leaderboard data yet.")
    lines = [f"**{i}.** <@{uid}> — {xp} XP" for i, (uid, xp) in enumerate(rows, 1)]
    await ctx.send("🏆 **GALAXY XP LEADERBOARD**\n" + "\n".join(lines))

@bot.command()
async def rep(ctx, member: discord.Member = None):
    if not member or member.bot or member.id == ctx.author.id:
        return await ctx.send("Usage: `!rep @member` (not yourself or a bot)")
    ensure_user(member.id)
    with db_connect() as db:
        db.execute("UPDATE galaxy_users SET rep=rep+1 WHERE user_id=?", (member.id,))
    await ctx.send(f"⭐ {member.mention} received reputation from {ctx.author.mention}!")

@bot.command()
async def thanks(ctx, member: discord.Member = None):
    if not member:
        return await ctx.send("Usage: `!thanks @member`")
    await ctx.send(f"💚 Thanks, {member.mention}! Galaxy appreciates you.")

@bot.command()
async def profile(ctx, member: discord.Member = None):
    member = member or ctx.author
    xp, coins, last, streak, rep = user_data(member.id)
    lvl = int((xp / 100) ** 0.5)
    await ctx.send(f"🌌 **{member.display_name}'s Galaxy Profile**\nLevel: {lvl}\nXP: {xp}\nCoins: {coins}\nDaily streak: {streak}\nReputation: {rep}")

@bot.command()
async def streak(ctx, member: discord.Member = None):
    member = member or ctx.author
    xp, coins, last, count, rep = user_data(member.id)
    await ctx.send(f"🔥 {member.display_name}'s daily streak: **{count}** days.")

@bot.command()
async def achievements(ctx):
    xp, coins, last, streak_count, rep = user_data(ctx.author.id)
    achievements_list = []
    if xp >= 100: achievements_list.append("🌱 First 100 XP")
    if streak_count >= 7: achievements_list.append("🔥 7-day streak")
    if rep >= 5: achievements_list.append("⭐ 5 reputation")
    await ctx.send("🏅 **Your achievements**\n" + ("\n".join(achievements_list) if achievements_list else "Keep chatting to unlock achievements!"))

@bot.command()
async def missions(ctx):
    await ctx.send("🎯 **Galaxy daily missions**\n• Chat with your community\n• Claim your daily reward with `!daily`\n• Help another member")

@bot.command()
async def userinfo(ctx, member: discord.Member = None):
    member = member or ctx.author
    embed = galaxy_fun_embed(ctx, "GALAXY MEMBER PROFILE", f"**{member.mention}**\n{member}")
    embed.add_field(name="🆔 USER ID", value=f"`{member.id}`", inline=False)
    embed.add_field(name="📅 JOINED SERVER", value=member.joined_at.strftime("%B %d, %Y") if member.joined_at else "Unknown", inline=True)
    embed.add_field(name="🪐 ACCOUNT CREATED", value=member.created_at.strftime("%B %d, %Y"), inline=True)
    embed.add_field(name="🎭 TOP ROLE", value=member.top_role.mention if member.top_role else "None", inline=False)
    embed.set_thumbnail(url=member.display_avatar.url)
    await ctx.send(embed=embed)

@bot.command()
async def blackjack(ctx):
    player = random.randint(12, 21)
    dealer = random.randint(15, 22)
    result = "You win! 🏆" if player <= 21 and (dealer > 21 or player > dealer) else ("It's a tie! 🤝" if player == dealer else "Dealer wins! 🃏")
    embed = galaxy_fun_embed(ctx, "GALAXY BLACKJACK", "🃏 **Practice round only. No bets, no coins, just fun.**")
    embed.add_field(name="YOUR HAND", value=f"**{player}**", inline=True)
    embed.add_field(name="DEALER", value=f"**{dealer}**", inline=True)
    embed.add_field(name="ROUND RESULT", value=f"**{result}**", inline=False)
    await ctx.send(embed=embed)

@bot.command()
async def shop(ctx):
    await ctx.send("🛍️ Galaxy shop is coming soon! Save your coins with `!daily`.")

@bot.command()
async def event(ctx):
    await ctx.send("🎉 Keep an eye on Galaxy announcements for upcoming events!")

# ==========================================
# STARTUP - ALL PERSISTENT VIEWS
# ==========================================

@bot.event
async def on_ready():
    global views_registered

    if not mute_expiry_checker.is_running():
        mute_expiry_checker.start()

    if not views_registered:
        bot.add_view(TicketView())
        bot.add_view(TicketCloseView())
        bot.add_view(MiddlemanPanel())
        bot.add_view(SupportPanel())
        bot.add_view(VerifyView())
        views_registered = True

    with db_connect() as db:
        active = db.execute("SELECT message_id FROM giveaways WHERE ended=0").fetchall()
    for (message_id,) in active:
        if message_id not in giveaway_views_registered:
            bot.add_view(GiveawayView(message_id), message_id=message_id)
            giveaway_views_registered.add(message_id)

    print(f"GalaxyBot online as {bot.user}")
    print(f"Claim roles loaded: {len(CLAIM_ROLE_IDS)}")
    print(f"Active giveaways restored: {len(active)}")
    if not CLAIM_ROLE_IDS:
        print("WARNING: No CLAIM_ROLE_IDS configured!")

# ==========================================
# RUN
# ==========================================

if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN environment variable is missing!")

threading.Thread(target=run_flask, daemon=True).start()
bot.run(TOKEN)
