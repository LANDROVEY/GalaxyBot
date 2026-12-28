import os
import asyncio
import threading
import re
import sqlite3
import random
from datetime import datetime, timezone

import discord
from discord.ext import commands
from flask import Flask

# ==========================================
# GALAXY CONFIGURATION
# ==========================================

TOKEN = os.getenv("DISCORD_TOKEN")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
CLIENT_ROLE_ID = int(os.getenv("CLIENT_ROLE_ID", "0"))
LOG_CHANNEL_ID = int(os.getenv("LOG_CHANNEL_ID", "0"))

MM_PANEL_CHANNEL_ID = int(os.getenv("MM_PANEL_CHANNEL_ID", "0"))
SUPPORT_PANEL_CHANNEL_ID = int(os.getenv("SUPPORT_PANEL_CHANNEL_ID", "0"))
MM_CATEGORY_ID = int(os.getenv("MM_CATEGORY_ID", "0"))
SUPPORT_CATEGORY_ID = int(os.getenv("SUPPORT_CATEGORY_ID", "0"))
TICKET_CLAIM_CHANNEL_ID = int(os.getenv("TICKET_CLAIM_CHANNEL_ID", "1585013186850062428"))

MEMBER_ROLE_ID = 1584192764655050812
UNVERIFIED_ROLE_ID = 1584192813434802257
VERIFY_CHANNEL_ID = 1585265147772145855

CLAIM_ROLE_IDS = {
    int(x.strip()) for x in os.getenv("CLAIM_ROLE_IDS", "").split(",")
    if x.strip().isdigit()
}

DB_PATH = os.getenv("GALAXY_DB_PATH", "galaxy.sqlite3")

# ==========================================
# GALAXY RANK ROLES
# LOWEST TO HIGHEST
# ==========================================

RANK_ROLES = [
    ("VOUCHED", 1584192655967920138),
    ("NOTIFICATIONS", 1584192704206872621),
    ("TICKET SUPPORT", 1584192611147710584),
    ("JUNIOR MM", 1584192342519324732),
    ("SENIOR MM", 1584192177263870083),
    ("HEAD MM", 1584192056983552081),
    ("HEAD ADMIN", 1584190621470429234),
    ("MODERATOR", 1584192496857260062),
    ("CO OWNER", 1584190238866018334),
]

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
            message_id INTEGER PRIMARY KEY,
            channel_id INTEGER NOT NULL,
            guild_id INTEGER NOT NULL,
            prize TEXT NOT NULL,
            host_id INTEGER NOT NULL,
            ended INTEGER NOT NULL DEFAULT 0,
            winner_id INTEGER,
            created_at TEXT NOT NULL
        )""")

        db.execute("""CREATE TABLE IF NOT EXISTS giveaway_entries (
            message_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            PRIMARY KEY(message_id, user_id)
        )""")

        db.execute("""CREATE TABLE IF NOT EXISTS galaxy_users (
            user_id INTEGER PRIMARY KEY,
            xp INTEGER DEFAULT 0,
            coins INTEGER DEFAULT 0,
            last_daily TEXT,
            streak INTEGER DEFAULT 0,
            rep INTEGER DEFAULT 0
        )""")

        db.execute("""CREATE TABLE IF NOT EXISTS suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            suggestion TEXT,
            created_at TEXT
        )""")

init_database()

def ensure_user(user_id):
    with db_connect() as db:
        db.execute(
            "INSERT OR IGNORE INTO galaxy_users(user_id) VALUES (?)",
            (user_id,)
        )

def user_data(user_id):
    ensure_user(user_id)

    with db_connect() as db:
        return db.execute(
            "SELECT xp, coins, last_daily, streak, rep "
            "FROM galaxy_users WHERE user_id=?",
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

# ==========================================
# PERMISSIONS AND HELPERS
# ==========================================

def can_claim(member):
    return any(
        role.id in CLAIM_ROLE_IDS
        for role in getattr(member, "roles", [])
    )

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

def is_galaxy_owner(ctx):
    return (
        ctx.author.id == ctx.guild.owner_id
        or (OWNER_ID != 0 and ctx.author.id == OWNER_ID)
    )

async def send_log(guild, message):
    if LOG_CHANNEL_ID:
        channel = guild.get_channel(LOG_CHANNEL_ID)

        if channel:
            await channel.send(message)

def ticket_staff_overwrites(guild):
    overwrites = {
        guild.default_role:
            discord.PermissionOverwrite(view_channel=False)
    }

    for rid in CLAIM_ROLE_IDS:
        role = guild.get_role(rid)

        if role:
            overwrites[role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_messages=True
            )

    if guild.me:
        overwrites[guild.me] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            manage_channels=True,
            manage_messages=True
        )

    return overwrites

async def find_member(guild, value):
    if guild is None:
        return None

    value = value.strip()

    match = re.fullmatch(r"<@!?(\d+)>", value)

    uid = int(match.group(1)) if match else (
        int(value) if value.isdigit() else None
    )

    if uid:
        member = guild.get_member(uid)

        if member:
            return member

        try:
            return await guild.fetch_member(uid)
        except (discord.NotFound, discord.HTTPException):
            return None

    for member in guild.members:
        if value.lower() in (
            member.name.lower(),
            member.display_name.lower(),
            str(member).lower()
        ):
            return member

    return None

# ==========================================
# RANK SYSTEM
# ==========================================

def get_member_rank_roles(member):
    return [
        (name, role_id, index)
        for index, (name, role_id) in enumerate(RANK_ROLES)
        if discord.utils.get(member.roles, id=role_id)
    ]

def get_rank_role(guild, role_id):
    return guild.get_role(role_id)

async def change_rank(ctx, member, direction):
    if not is_galaxy_owner(ctx):
        return await ctx.send(
            "❌ Only the server owner or configured bot owner can change ranks."
        )

    if member.bot:
        return await ctx.send("❌ You cannot change a bot's rank.")

    if not ctx.guild.me.guild_permissions.manage_roles:
        return await ctx.send(
            "❌ I need the **Manage Roles** permission."
        )

    current_roles = get_member_rank_roles(member)

    if len(current_roles) > 1:
        return await ctx.send(
            "❌ This member has multiple Galaxy rank roles. "
            "Please fix their rank roles manually first."
        )

    if current_roles:
        current_name, current_id, current_index = current_roles[0]
    else:
        current_name = None
        current_id = None
        current_index = -1

    if direction == 1:
        # Rank up
        new_index = current_index + 1

        if new_index >= len(RANK_ROLES):
            return await ctx.send(
                f"🏆 **{member.display_name}** already has the highest rank!"
            )

        new_name, new_id = RANK_ROLES[new_index]

    else:
        # Rank down
        if current_index == -1:
            return await ctx.send(
                f"❌ **{member.display_name}** doesn't have a Galaxy rank."
            )

        new_index = current_index - 1

        if new_index < 0:
            return await ctx.send(
                f"❌ **{member.display_name}** is already at the lowest rank."
            )

        new_name, new_id = RANK_ROLES[new_index]

    old_role = get_rank_role(ctx.guild, current_id) if current_id else None
    new_role = get_rank_role(ctx.guild, new_id)

    if not new_role:
        return await ctx.send(
            f"❌ The **{new_name}** role was not found. Check the role ID."
        )

    if old_role and old_role >= ctx.guild.me.top_role:
        return await ctx.send(
            "❌ My highest role must be above the member's current rank."
        )

    if new_role >= ctx.guild.me.top_role:
        return await ctx.send(
            "❌ My highest role must be above the new rank role."
        )

    try:
        await member.add_roles(
            new_role,
            reason=f"Galaxy rank changed by {ctx.author}"
        )

        if old_role:
            await member.remove_roles(
                old_role,
                reason=f"Galaxy rank changed by {ctx.author}"
            )

    except discord.Forbidden:
        return await ctx.send(
            "❌ Discord blocked this rank change. "
            "Check Manage Roles and the bot's role position."
        )

    except discord.HTTPException:
        return await ctx.send(
            "❌ Something went wrong while changing the rank."
        )

    action = "PROMOTED" if direction == 1 else "DEMOTED"

    embed = discord.Embed(
        title=f"🌌 GALAXY RANK {action}",
        description=(
            f"**Member:** {member.mention}\n"
            f"**Previous Rank:** {current_name or 'No rank'}\n"
            f"**New Rank:** {new_name}\n"
            f"**Changed By:** {ctx.author.mention}"
        ),
        color=discord.Color.blurple()
    )

    await ctx.send(embed=embed)

    await send_log(
        ctx.guild,
        f"🌌 **RANK {action}**\n"
        f"Member: {member.mention}\n"
        f"Previous: {current_name or 'No rank'}\n"
        f"New: {new_name}\n"
        f"Changed by: {ctx.author.mention}"
    )

@bot.command()
async def rankup(ctx, member: discord.Member = None):
    if not member:
        return await ctx.send("Usage: `!rankup @user`")

    await change_rank(ctx, member, 1)

@bot.command()
async def rankdown(ctx, member: discord.Member = None):
    if not member:
        return await ctx.send("Usage: `!rankdown @user`")

    await change_rank(ctx, member, -1)

@bot.command()
async def rank(ctx, member: discord.Member = None):
    member = member or ctx.author

    ranks = get_member_rank_roles(member)

    if not ranks:
        return await ctx.send(
            f"🌌 **{member.display_name}** has no Galaxy rank."
        )

    if len(ranks) > 1:
        return await ctx.send(
            f"⚠️ **{member.display_name}** has multiple Galaxy rank roles."
        )

    name, role_id, index = ranks[0]

    embed = discord.Embed(
        title="🌌 GALAXY RANK",
        description=(
            f"**Member:** {member.mention}\n"
            f"**Current Rank:** {name}\n"
            f"**Rank Position:** {index + 1}/{len(RANK_ROLES)}"
        ),
        color=discord.Color.blurple()
    )

    await ctx.send(embed=embed)

# ==========================================
# VERIFICATION
# ==========================================

class VerifyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Verify",
        emoji="✅",
        style=discord.ButtonStyle.success,
        custom_id="galaxy_verify_button"
    )
    async def verify(self, interaction, button):
        member = interaction.user
        guild = interaction.guild

        if guild is None or not isinstance(member, discord.Member):
            return await interaction.response.send_message(
                "Use this button inside the server.",
                ephemeral=True
            )

        member_role = guild.get_role(MEMBER_ROLE_ID)
        unverified_role = guild.get_role(UNVERIFIED_ROLE_ID)

        if not member_role or not unverified_role:
            return await interaction.response.send_message(
                "Verification roles are missing. Contact staff.",
                ephemeral=True
            )

        if member_role in member.roles:
            return await interaction.response.send_message(
                "You're already verified! 🌌",
                ephemeral=True
            )

        if unverified_role not in member.roles:
            return await interaction.response.send_message(
                "You don't have the Unverified role.",
                ephemeral=True
            )

        try:
            await member.add_roles(
                member_role,
                reason="Galaxy verification"
            )

            await member.remove_roles(
                unverified_role,
                reason="Galaxy verification"
            )

            await interaction.response.send_message(
                "✅ You're verified! Welcome to Galaxy!",
                ephemeral=True
            )

        except discord.Forbidden:
            await interaction.response.send_message(
                "I can't manage these roles. Check my role position and Manage Roles permission.",
                ephemeral=True
            )

@bot.listen("on_member_join")
async def assign_unverified(member):
    role = member.guild.get_role(UNVERIFIED_ROLE_ID)

    if role:
        try:
            await member.add_roles(
                role,
                reason="New member requires verification"
            )
        except discord.Forbidden:
            print("Could not assign Unverified role. Check bot permissions/role hierarchy.")

@bot.listen("on_ready")
async def post_verification_panel():
    channel = bot.get_channel(VERIFY_CHANNEL_ID)

    if not isinstance(channel, discord.TextChannel):
        print("Verify channel not found. Check VERIFY_CHANNEL_ID.")
        return

    async for message in channel.history(limit=50):
        if (
            message.author == bot.user
            and message.embeds
            and message.embeds[0].title == "🌌 GALAXY VERIFICATION"
        ):
            return

    embed = discord.Embed(
        title="🌌 GALAXY VERIFICATION",
        description=(
            "Welcome to Galaxy!\n\n"
            "**Before you have access to the other channels, you must verify.**\n\n"
            "Press the button below to become a verified member."
        ),
        color=discord.Color.blurple()
    )

    await channel.send(embed=embed, view=VerifyView())

    print("Verification panel posted.")

# ==========================================
# TICKET EMBEDS AND VIEWS
# ==========================================

def create_ticket_embed(
    ticket_type,
    creator,
    other_member=None,
    giving=None,
    receiving=None,
    seconds=None,
    claimed_by=None
):
    description = (
        "✦ **MIDDLEMAN SERVICES**\nA new trade request has been created."
        if ticket_type == "Middleman"
        else "✦ **SUPPORT CENTER**\nA new support request has been created."
    )

    embed = discord.Embed(
        title="🌌 GALAXY",
        description=description,
        color=discord.Color.blurple()
    )

    if other_member:
        embed.add_field(
            name="👥 TRADE PARTICIPANTS",
            value=(
                f"**Trader 1:** {creator.mention}\n"
                f"**Trader 2:** {other_member.mention}"
            ),
            inline=False
        )

        embed.add_field(
            name="📦 WHAT THEY'RE GIVING",
            value=(giving or "Not provided")[:1024],
            inline=False
        )

        embed.add_field(
            name="🎁 WHAT THEY'RE RECEIVING",
            value=(receiving or "Not provided")[:1024],
            inline=False
        )

    else:
        embed.add_field(
            name="👤 TICKET CREATOR",
            value=creator.mention,
            inline=False
        )

    if claimed_by:
        status = f"🔒 **Claimed by {claimed_by.mention}**"
    elif seconds is not None:
        status = f"🔒 Claiming is locked for **{seconds} seconds**."
    else:
        status = "🟢 **Ready for an authorized staff member to claim.**"

    embed.add_field(
        name="🎫 TICKET STATUS",
        value=status,
        inline=False
    )

    embed.set_footer(text="GALAXY • TRUSTED TRADING SERVICES")

    return embed

class TicketView(discord.ui.View):
    def __init__(self, disabled=False):
        super().__init__(timeout=None)
        self.claim.disabled = disabled

    @discord.ui.button(
        label="Claim Ticket",
        style=discord.ButtonStyle.primary,
        emoji="🎫",
        custom_id="galaxy_claim_ticket"
    )
    async def claim(self, interaction, button):
        if not can_claim(interaction.user):
            return await interaction.response.send_message(
                "❌ You don't have permission to claim tickets.",
                ephemeral=True
            )

        match = re.search(
            r"<#(\d+)>",
            interaction.message.content or ""
        )

        if not match:
            return await interaction.response.send_message(
                "❌ Original ticket not found.",
                ephemeral=True
            )

        ticket_id = int(match.group(1))

        if ticket_id in active_claims:
            return await interaction.response.send_message(
                "❌ This ticket has already been claimed.",
                ephemeral=True
            )

        ticket = interaction.guild.get_channel(ticket_id)

        if not ticket:
            return await interaction.response.send_message(
                "❌ Ticket no longer exists.",
                ephemeral=True
            )

        active_claims[ticket_id] = interaction.user.id

        button.disabled = True
        button.label = "Ticket Claimed"
        button.style = discord.ButtonStyle.success

        embed = discord.Embed.from_dict(
            interaction.message.embeds[0].to_dict()
        )

        for i, field in enumerate(embed.fields):
            if field.name == "🎫 TICKET STATUS":
                embed.set_field_at(
                    i,
                    name=field.name,
                    value=f"🔒 **Claimed by {interaction.user.mention}**",
                    inline=False
                )
                break

        await interaction.response.edit_message(
            embed=embed,
            view=self
        )

        await ticket.send(
            f"🔒 {interaction.user.mention} has claimed this ticket."
        )

        await send_log(
            interaction.guild,
            f"🎫 {interaction.user.mention} claimed {ticket.mention}"
        )

class TicketCloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Close Ticket",
        style=discord.ButtonStyle.danger,
        emoji="🔒",
        custom_id="galaxy_close_ticket"
    )
    async def close(self, interaction, button):
        if not can_close(interaction.user):
            return await interaction.response.send_message(
                "❌ Only authorized Galaxy staff can close tickets.",
                ephemeral=True
            )

        await interaction.response.send_message(
            "🔒 Ticket will close in 5 seconds."
        )

        await send_log(
            interaction.guild,
            f"🔒 Ticket {interaction.channel.name} closed by {interaction.user}"
        )

        await asyncio.sleep(5)

        active_claims.pop(interaction.channel.id, None)

        try:
            await interaction.channel.delete(
                reason=f"Ticket closed by {interaction.user}"
            )
        except discord.HTTPException:
            pass

async def ticket_countdown(
    message,
    ticket_channel,
    ticket_type,
    creator,
    other_member=None,
    giving=None,
    receiving=None
):
    for seconds in range(10, 0, -1):
        if ticket_channel.id in active_claims:
            return

        embed = create_ticket_embed(
            ticket_type,
            creator,
            other_member,
            giving,
            receiving,
            seconds=seconds
        )

        try:
            await message.edit(
                embed=embed,
                view=TicketView(disabled=True)
            )
        except discord.HTTPException:
            return

        await asyncio.sleep(1)

    if ticket_channel.id not in active_claims:
        embed = create_ticket_embed(
            ticket_type,
            creator,
            other_member,
            giving,
            receiving
        )

        try:
            await message.edit(
                embed=embed,
                view=TicketView()
            )

            await ticket_channel.send(
                "🔓 **Claiming is now unlocked! Staff can claim this ticket.**"
            )

        except discord.HTTPException:
            pass

async def create_ticket(
    interaction,
    ticket_type,
    other_member=None,
    giving=None,
    receiving=None
):
    guild = interaction.guild

    if guild is None:
        return await interaction.response.send_message(
            "Server only.",
            ephemeral=True
        )

    category_id = (
        MM_CATEGORY_ID
        if ticket_type == "Middleman"
        else SUPPORT_CATEGORY_ID
    )

    category = guild.get_channel(category_id)
    claim_channel = guild.get_channel(TICKET_CLAIM_CHANNEL_ID)

    if not isinstance(category, discord.CategoryChannel):
        return await interaction.response.send_message(
            "❌ Ticket category not found. Check its ID.",
            ephemeral=True
        )

    if not isinstance(claim_channel, discord.TextChannel):
        return await interaction.response.send_message(
            "❌ Ticket claim channel not found. Check its ID.",
            ephemeral=True
        )

    for existing in category.text_channels:
        if (
            is_ticket(existing)
            and get_ticket_creator(existing) == interaction.user.id
        ):
            return await interaction.response.send_message(
                f"❌ You already have a ticket: {existing.mention}",
                ephemeral=True
            )

    overwrites = ticket_staff_overwrites(guild)

    overwrites[interaction.user] = discord.PermissionOverwrite(
        view_channel=True,
        send_messages=True,
        read_message_history=True,
        attach_files=True,
        embed_links=True
    )

    if other_member:
        overwrites[other_member] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            attach_files=True,
            embed_links=True
        )

    prefix = "gms" if ticket_type == "Middleman" else "support"

    await interaction.response.defer(ephemeral=True)

    ticket = await guild.create_text_channel(
        name=f"{prefix}-{interaction.user.name}".lower().replace(" ", "-")[:90],
        category=category,
        overwrites=overwrites,
        topic=(
            f"GALAXY_TICKET | type={ticket_type} | "
            f"creator={interaction.user.id}"
        )
    )

    await interaction.followup.send(
        f"✅ Ticket created: {ticket.mention}",
        ephemeral=True
    )

    embed = create_ticket_embed(
        ticket_type,
        interaction.user,
        other_member,
        giving,
        receiving,
        seconds=10
    )

    mentions = interaction.user.mention + (
        f" {other_member.mention}" if other_member else ""
    )

    await ticket.send(
        content=mentions,
        embed=embed,
        view=TicketCloseView()
    )

    notice = await claim_channel.send(
        content=(
            f"🎫 **NEW {ticket_type.upper()} TICKET**\n"
            f"Ticket: {ticket.mention}\n"
            f"Created by: {interaction.user.mention}"
        ),
        embed=embed,
        view=TicketView(disabled=True)
    )

    asyncio.create_task(
        ticket_countdown(
            notice,
            ticket,
            ticket_type,
            interaction.user,
            other_member,
            giving,
            receiving
        )
    )

    await send_log(
        guild,
        f"📩 New {ticket_type} ticket: {ticket.mention} | {interaction.user.mention}"
    )

class MiddlemanModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(
            title="Galaxy Middleman Request",
            timeout=300
        )

        self.other_user = discord.ui.TextInput(
            label="Other Trader",
            placeholder="Enter @mention or user ID",
            max_length=100
        )

        self.giving = discord.ui.TextInput(
            label="What are you giving?",
            style=discord.TextStyle.paragraph,
            max_length=1000
        )

        self.receiving = discord.ui.TextInput(
            label="What are you getting?",
            style=discord.TextStyle.paragraph,
            max_length=1000
        )

        self.add_item(self.other_user)
        self.add_item(self.giving)
        self.add_item(self.receiving)

    async def on_submit(self, interaction):
        other = await find_member(
            interaction.guild,
            self.other_user.value
        )

        if not other:
            return await interaction.response.send_message(
                "❌ User not found. Try their mention or ID.",
                ephemeral=True
            )

        if other.id == interaction.user.id or other.bot:
            return await interaction.response.send_message(
                "❌ Choose another human member.",
                ephemeral=True
            )

        await create_ticket(
            interaction,
            "Middleman",
            other,
            self.giving.value,
            self.receiving.value
        )

class MiddlemanPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Request Middleman",
        style=discord.ButtonStyle.primary,
        emoji="🤝",
        custom_id="galaxy_middleman_panel"
    )
    async def open_mm(self, interaction, button):
        await interaction.response.send_modal(
            MiddlemanModal()
        )

class SupportPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Open Support Ticket",
        style=discord.ButtonStyle.primary,
        emoji="🎧",
        custom_id="galaxy_support_panel"
    )
    async def open_support(self, interaction, button):
        await create_ticket(interaction, "Support")

# ==========================================
# GIVEAWAYS
# ==========================================

def giveaway_embed(prize, host_id, count, ended=False, winner_id=None):
    embed = discord.Embed(
        title="🌌 GALAXY GIVEAWAY",
        description=(
            f"**Prize:** {prize}\n\n"
            f"**Hosted by:** <@{host_id}>\n"
            f"**Entries:** {count}\n\n"
            + (
                "🏁 **GIVEAWAY ENDED**"
                if ended
                else "Press **Enter Giveaway** to join!"
            )
        ),
        color=discord.Color.from_rgb(125, 75, 220)
    )

    if winner_id:
        embed.add_field(
            name="🏆 Winner",
            value=f"<@{winner_id}>",
            inline=False
        )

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
            row = db.execute(
                "SELECT prize, host_id, ended FROM giveaways WHERE message_id=?",
                (self.message_id,)
            ).fetchone()

            if not row or row[2]:
                return await interaction.response.send_message(
                    "This giveaway has ended.",
                    ephemeral=True
                )

            if entering:
                db.execute(
                    "INSERT OR IGNORE INTO giveaway_entries VALUES (?, ?)",
                    (self.message_id, interaction.user.id)
                )
            else:
                db.execute(
                    "DELETE FROM giveaway_entries WHERE message_id=? AND user_id=?",
                    (self.message_id, interaction.user.id)
                )

            count = db.execute(
                "SELECT COUNT(*) FROM giveaway_entries WHERE message_id=?",
                (self.message_id,)
            ).fetchone()[0]

        await interaction.response.edit_message(
            embed=giveaway_embed(row[0], row[1], count),
            view=self
        )

    @discord.ui.button(
        label="Enter Giveaway",
        style=discord.ButtonStyle.success,
        emoji="🎉"
    )
    async def enter(self, interaction, button):
        await self.update(interaction, True)

    @discord.ui.button(
        label="Leave Giveaway",
        style=discord.ButtonStyle.secondary,
        emoji="↩️"
    )
    async def leave(self, interaction, button):
        await self.update(interaction, False)

async def finish_giveaway(channel, message, row):
    message_id, prize, host_id = row

    with db_connect() as db:
        entrants = [
            x[0]
            for x in db.execute(
                "SELECT user_id FROM giveaway_entries WHERE message_id=?",
                (message_id,)
            ).fetchall()
        ]

        winner = random.choice(entrants) if entrants else None

        db.execute(
            "UPDATE giveaways SET ended=1, winner_id=? WHERE message_id=?",
            (winner, message_id)
        )

    await message.edit(
        embed=giveaway_embed(
            prize,
            host_id,
            len(entrants),
            True,
            winner
        ),
        view=None
    )

    if winner:
        await channel.send(
            f"🎉 Congratulations <@{winner}>! You won **{prize}**!"
        )

        await send_log(
            channel.guild,
            f"🎉 Giveaway winner: <@{winner}> — **{prize}**"
        )

    else:
        await channel.send(
            f"Giveaway for **{prize}** ended with no entries."
        )

@bot.command()
async def giveaway(ctx, *, prize=None):
    if not can_claim(ctx.author):
        return await ctx.send(
            "❌ Only authorized staff can start giveaways."
        )

    if not prize:
        return await ctx.send(
            "Usage: `!giveaway any prize`"
        )

    prize = prize.strip()[:200]

    msg = await ctx.send(
        embed=giveaway_embed(prize, ctx.author.id, 0)
    )

    with db_connect() as db:
        db.execute(
            "INSERT INTO giveaways(message_id, channel_id, guild_id, prize, host_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                msg.id,
                ctx.channel.id,
                ctx.guild.id,
                prize,
                ctx.author.id,
                datetime.now(timezone.utc).isoformat()
            )
        )

    view = GiveawayView(msg.id)

    await msg.edit(view=view)

    bot.add_view(
        GiveawayView(msg.id),
        message_id=msg.id
    )

    giveaway_views_registered.add(msg.id)

@bot.command()
async def endgiveaway(ctx):
    if not can_claim(ctx.author):
        return await ctx.send(
            "❌ Only authorized staff can end giveaways."
        )

    with db_connect() as db:
        row = db.execute(
            "SELECT message_id, prize, host_id FROM giveaways "
            "WHERE channel_id=? AND ended=0 "
            "ORDER BY created_at DESC LIMIT 1",
            (ctx.channel.id,)
        ).fetchone()

    if not row:
        return await ctx.send(
            "❌ No active giveaway in this channel."
        )

    try:
        msg = await ctx.channel.fetch_message(row[0])

    except discord.NotFound:
        with db_connect() as db:
            db.execute(
                "UPDATE giveaways SET ended=1 WHERE message_id=?",
                (row[0],)
            )

        return await ctx.send(
            "❌ Giveaway message not found; marked ended."
        )

    await finish_giveaway(ctx.channel, msg, row)

# ==========================================
# TICKET AND SERVER COMMANDS
# ==========================================

@bot.command()
async def add(ctx, member: discord.Member = None):
    if not is_ticket(ctx.channel):
        return await ctx.send(
            "❌ This only works inside a Galaxy ticket."
        )

    if not can_close(ctx.author):
        return await ctx.send(
            "❌ Only staff can add people."
        )

    if not member:
        return await ctx.send(
            "Usage: `!add @user`"
        )

    if member.bot:
        return await ctx.send(
            "❌ You cannot add a bot."
        )

    if ctx.channel.overwrites_for(member).view_channel is True:
        return await ctx.send(
            "❌ They already have access."
        )

    await ctx.channel.set_permissions(
        member,
        view_channel=True,
        send_messages=True,
        read_message_history=True,
        attach_files=True,
        embed_links=True
    )

    await ctx.send(
        f"✅ {member.mention} added to this ticket."
    )

    await send_log(
        ctx.guild,
        f"➕ {member.mention} added to {ctx.channel.mention} by {ctx.author.mention}"
    )

@bot.command()
@commands.has_permissions(administrator=True)
async def galaxysetup(ctx):
    mm = ctx.guild.get_channel(MM_PANEL_CHANNEL_ID)
    support = ctx.guild.get_channel(SUPPORT_PANEL_CHANNEL_ID)

    if (
        not isinstance(mm, discord.TextChannel)
        or not isinstance(support, discord.TextChannel)
    ):
        return await ctx.send(
            "❌ Check your Middleman and Support panel channel IDs."
        )

    e1 = discord.Embed(
        title="🌌 GALAXY MIDDLEMAN SERVICES",
        description=(
            "Need a trusted middleman for your trade?\n"
            "Click below to open a private Middleman ticket.\n\n"
            "✦ Professional service\n"
            "✦ Dedicated staff\n"
            "✦ Private ticket support"
        ),
        color=discord.Color.blurple()
    )

    e2 = discord.Embed(
        title="🌌 GALAXY SUPPORT CENTER",
        description=(
            "Need assistance? Open a private support ticket "
            "for questions, reports, or server help."
        ),
        color=discord.Color.blurple()
    )

    await mm.send(embed=e1, view=MiddlemanPanel())
    await support.send(embed=e2, view=SupportPanel())

    await ctx.send(
        "✅ Galaxy ticket panels posted!"
    )

@bot.command()
async def ban(ctx, member: discord.Member = None, *, reason="No reason provided"):
    if not can_claim(ctx.author):
        return await ctx.send(
            "❌ Only authorized Galaxy staff can use this command."
        )

    if member is None:
        return await ctx.send(
            "Usage: `!ban @user reason`"
        )

    if member.id == ctx.author.id:
        return await ctx.send(
            "❌ You cannot ban yourself."
        )

    if member.id == ctx.guild.owner_id:
        return await ctx.send(
            "❌ You cannot ban the server owner."
        )

    if (
        member.top_role >= ctx.author.top_role
        and ctx.author.id != ctx.guild.owner_id
    ):
        return await ctx.send(
            "❌ You cannot ban someone with an equal or higher role than yours."
        )

    if not ctx.guild.me.guild_permissions.ban_members:
        return await ctx.send(
            "❌ I need the **Ban Members** permission to do that."
        )

    if member.top_role >= ctx.guild.me.top_role:
        return await ctx.send(
            "❌ My highest role must be above that member's highest role."
        )

    reason = reason.strip() or "No reason provided"

    try:
        await member.ban(
            reason=f"Banned by {ctx.author} ({ctx.author.id}): {reason}"
        )

    except discord.Forbidden:
        return await ctx.send(
            "❌ Discord blocked the ban. Check my permissions and role hierarchy."
        )

    except discord.HTTPException:
        return await ctx.send(
            "❌ The ban failed. Please try again."
        )

    await ctx.send(
        f"🔨 **{member}** has been banned.\n**Reason:** {reason}"
    )

    await send_log(
        ctx.guild,
        f"🔨 **Member Banned**\n"
        f"**User:** {member} (`{member.id}`)\n"
        f"**Moderator:** {ctx.author.mention}\n"
        f"**Reason:** {reason}"
    )

@bot.command()
async def unban(ctx, user_id: str = None, *, reason="No reason provided"):
    if not can_claim(ctx.author):
        return await ctx.send(
            "❌ Only authorized Galaxy staff can use this command."
        )

    if not user_id:
        return await ctx.send(
            "Usage: `!unban USER_ID reason`\n"
            "Example: `!unban 123456789012345678 Appeal accepted`"
        )

    user_id = user_id.strip()

    match = re.fullmatch(r"<@!?(\d+)>", user_id)

    if match:
        user_id = match.group(1)

    if not user_id.isdigit():
        return await ctx.send(
            "❌ Please provide a valid Discord user ID or mention."
        )

    if not ctx.guild.me.guild_permissions.ban_members:
        return await ctx.send(
            "❌ I need the **Ban Members** permission to unban users."
        )

    user = discord.Object(id=int(user_id))
    reason = reason.strip() or "No reason provided"

    try:
        await ctx.guild.unban(
            user,
            reason=f"Unbanned by {ctx.author} ({ctx.author.id}): {reason}"
        )

    except discord.NotFound:
        return await ctx.send(
            "❌ That user is not currently banned from this server."
        )

    except discord.Forbidden:
        return await ctx.send(
            "❌ Discord blocked the unban. Check my permissions."
        )

    except discord.HTTPException:
        return await ctx.send(
            "❌ The unban failed. Please try again."
        )

    await ctx.send(
        f"✅ User ID `{user_id}` has been unbanned.\n**Reason:** {reason}"
    )

    await send_log(
        ctx.guild,
        f"✅ **Member Unbanned**\n"
        f"**User ID:** `{user_id}`\n"
        f"**Moderator:** {ctx.author.mention}\n"
        f"**Reason:** {reason}"
    )

@bot.command()
async def close(ctx):
    if not is_ticket(ctx.channel):
        return await ctx.send(
            "❌ This only works inside a ticket."
        )

    if not can_close(ctx.author):
        return await ctx.send(
            "❌ Only authorized staff can close tickets."
        )

    await ctx.send(
        "🔒 Closing ticket in 5 seconds..."
    )

    await send_log(
        ctx.guild,
        f"🔒 {ctx.channel.name} closed by {ctx.author}"
    )

    await asyncio.sleep(5)

    active_claims.pop(ctx.channel.id, None)

    await ctx.channel.delete(
        reason=f"Closed by {ctx.author}"
    )

# ==========================================
# JEFF COMMAND
# ==========================================

class JeffView(discord.ui.View):
    def __init__(self, target):
        super().__init__(timeout=None)
        self.target_id = target.id

    @discord.ui.button(
        label="JOIN US",
        style=discord.ButtonStyle.success,
        emoji="🌌"
    )
    async def join(self, interaction, button):
        if interaction.user.id != self.target_id:
            return await interaction.response.send_message(
                "Only the mentioned member can use this button.",
                ephemeral=True
            )

        member = interaction.guild.get_member(self.target_id)
        role = interaction.guild.get_role(CLIENT_ROLE_ID)

        if not member or not role:
            return await interaction.response.send_message(
                "Member or Client role not found.",
                ephemeral=True
            )

        if (
            not interaction.guild.me.guild_permissions.manage_roles
            or role >= interaction.guild.me.top_role
        ):
            return await interaction.response.send_message(
                "Bot needs Manage Roles and a higher role.",
                ephemeral=True
            )

        await member.add_roles(
            role,
            reason="Joined Galaxy"
        )

        await interaction.response.send_message(
            "✅ Client role added!",
            ephemeral=True
        )

    @discord.ui.button(
        label="LEAVE",
        style=discord.ButtonStyle.danger,
        emoji="🚪"
    )
    async def leave(self, interaction, button):
        if interaction.user.id != self.target_id:
            return await interaction.response.send_message(
                "Only the mentioned member can use this button.",
                ephemeral=True
            )

        member = interaction.guild.get_member(self.target_id)

        if not member:
            return await interaction.response.send_message(
                "Member not found.",
                ephemeral=True
            )

        if (
            not interaction.guild.me.guild_permissions.kick_members
            or member.top_role >= interaction.guild.me.top_role
        ):
            return await interaction.response.send_message(
                "Bot cannot remove this member. Check permissions and role order.",
                ephemeral=True
            )

        await member.kick(
            reason="Member selected LEAVE on Galaxy invitation"
        )

        await interaction.response.send_message(
            "You have been removed from the server.",
            ephemeral=True
        )

@bot.command()
async def jeff(ctx, member: discord.Member = None):
    if not can_claim(ctx.author):
        return await ctx.send(
            "❌ Only authorized staff can use this command."
        )

    if not member:
        return await ctx.send(
            "Usage: `!jeff @user`"
        )

    channel_ref = (
        f"<#{MM_PANEL_CHANNEL_ID}>"
        if MM_PANEL_CHANNEL_ID
        else "request-a-middleman"
    )

    embed = discord.Embed(
        title="💔 You just got scammed by Jeff...",
        description=(
            "Every trade done with a Galaxy middleman is protected.\n\n"
            "Join Galaxy's MM Service:\n"
            "✔ Trusted staff\n"
            "✔ Private trade support\n\n"
            f"▸・{channel_ref}"
        ),
        color=discord.Color.red()
    )

    await ctx.send(
        embed=embed,
        view=JeffView(member)
    )

# ==========================================
# FUN COMMANDS + XP / LEVELS / COINS
# ==========================================

@bot.listen("on_message")
async def galaxy_xp_listener(message):
    if message.author.bot or not message.guild:
        return

    ensure_user(message.author.id)

    with db_connect() as db:
        gained = random.randint(5, 12)

        db.execute(
            "UPDATE galaxy_users SET xp=xp+? WHERE user_id=?",
            (gained, message.author.id)
        )

    if message.author.id in afk_users:
        reason = afk_users.pop(message.author.id)

        await message.channel.send(
            f"Welcome back {message.author.mention}! Your AFK status was removed."
        )

    for mentioned in message.mentions:
        if mentioned.id in afk_users:
            await message.channel.send(
                f"💤 {mentioned.display_name} is AFK: {afk_users[mentioned.id]}"
            )

@bot.command()
async def hug(ctx, member: discord.Member = None):
    if not member:
        return await ctx.send(
            "Usage: `!hug @user`"
        )

    await ctx.send(
        f"🤗 {ctx.author.mention} sends a friendly hug to {member.mention}!"
    )

@bot.command()
async def ship(ctx, first: discord.Member = None, second: discord.Member = None):
    first = first or ctx.author

    if second is None:
        possible = [
            m for m in ctx.guild.members
            if not m.bot and m.id != first.id
        ]

        if not possible:
            return await ctx.send(
                "Not enough members to use this command."
            )

        second = random.choice(possible)

    score = random.randint(0, 100)

    await ctx.send(
        f"💞 {first.display_name} + {second.display_name} = "
        f"**{score}%** friendship compatibility!"
    )

@bot.command(name="8ball")
async def eightball(ctx, *, question=None):
    if not question:
        return await ctx.send(
            "Ask me something! Example: `!8ball will I win?`"
        )

    await ctx.send(
        "🎱 " + random.choice([
            "Absolutely!",
            "Probably!",
            "Maybe.",
            "Ask again later.",
            "I don't think so.",
            "Definitely not!"
        ])
    )

@bot.command()
async def joke(ctx):
    await ctx.send(
        random.choice([
            "Why did the computer get cold? It left its Windows open. 😂",
            "Why was the math book sad? It had too many problems. 😂",
            "I told my bot a joke. It didn't react. Typical. 🤖"
        ])
    )

@bot.command()
async def meme(ctx):
    await ctx.send(
        random.choice([
            "When the Wi-Fi disconnects: my villain origin story. 😭",
            "Me: one more game. Also me: sees sunrise. 💀",
            "That moment the bot actually works first try. 🥳"
        ])
    )

@bot.command()
async def coinflip(ctx):
    await ctx.send(
        f"🪙 It landed on **{random.choice(['Heads', 'Tails'])}**!"
    )

@bot.command()
async def roll(ctx, sides: int = 6):
    if sides < 2 or sides > 1000:
        return await ctx.send(
            "Choose between 2 and 1000 sides."
        )

    await ctx.send(
        f"🎲 You rolled **{random.randint(1, sides)}**!"
    )

@bot.command()
async def rate(ctx, *, thing=None):
    if not thing:
        return await ctx.send(
            "Usage: `!rate something`"
        )

    await ctx.send(
        f"⭐ I'd rate **{thing[:100]}** a **{random.randint(0, 100)}/100**!"
    )

@bot.command()
async def roast(ctx, member: discord.Member = None):
    member = member or ctx.author

    await ctx.send(
        f"🔥 {member.mention}, your Wi-Fi has more commitment "
        "than your game strategy. (Just a joke!)"
    )

@bot.command()
async def pick(ctx, *, choices=None):
    if not choices or len(choices.split(",")) < 2:
        return await ctx.send(
            "Usage: `!pick pizza, burgers, tacos`"
        )

    await ctx.send(
        f"🤔 I pick **{random.choice([x.strip() for x in choices.split(',') if x.strip()])}**!"
    )

@bot.command()
async def rps(ctx, choice=None):
    options = ["rock", "paper", "scissors"]

    if not choice or choice.lower() not in options:
        return await ctx.send(
            "Usage: `!rps rock` (or paper/scissors)"
        )

    bot_choice = random.choice(options)
    result = "It's a tie!"

    if (
        choice.lower(),
        bot_choice
    ) in [
        ("rock", "scissors"),
        ("paper", "rock"),
        ("scissors", "paper")
    ]:
        result = "You win!"

    elif choice.lower() != bot_choice:
        result = "I win!"

    await ctx.send(
        f"✊ You chose **{choice.lower()}**, "
        f"I chose **{bot_choice}**. {result}"
    )

@bot.command()
async def trivia(ctx):
    question, answer, choices = random.choice([
        ("What is the largest planet?", "jupiter", "Mars, Jupiter, Venus"),
        ("How many sides does a hexagon have?", "six", "Five, Six, Eight"),
        ("What is the capital of Japan?", "tokyo", "Seoul, Tokyo, Beijing")
    ])

    await ctx.send(
        f"🧠 **{question}**\n"
        f"Choices: {choices}\n"
        "Answer with `!answer your-answer`."
    )

@bot.command()
async def answer(ctx, *, response=None):
    await ctx.send(
        "Thanks for answering! Use `!trivia` for another question."
    )

@bot.command()
async def guess(ctx):
    number = random.randint(1, 10)

    await ctx.send(
        f"🔢 Guess a number from 1–10 using `!guessnumber number`. "
        f"(This round's answer is {number}.)"
    )

@bot.command()
async def guessnumber(ctx, number: int = None):
    if number is None:
        return await ctx.send(
            "Usage: `!guessnumber 5`"
        )

    await ctx.send(
        "🎉 Correct!" if number == 7
        else "Not this time! The lucky number was 7."
    )

@bot.command()
async def wordle(ctx):
    word = random.choice([
        "GALAXY",
        "PLANET",
        "ROCKET",
        "TICKET"
    ])

    await ctx.send(
        f"🔤 Mini word challenge: guess a six-letter Galaxy-themed word! "
        f"(For this demo, answer: **{word}**.)"
    )

@bot.command()
async def afk(ctx, *, reason="AFK"):
    afk_users[ctx.author.id] = reason[:150]

    await ctx.send(
        f"💤 {ctx.author.mention} is now AFK: {reason[:150]}"
    )

@bot.command()
async def poll(ctx, *, question=None):
    if not question:
        return await ctx.send(
            "Usage: `!poll Should we host an event?`"
        )

    msg = await ctx.send(
        f"📊 **Poll:** {question}"
    )

    await msg.add_reaction("👍")
    await msg.add_reaction("👎")

@bot.command()
async def suggest(ctx, *, suggestion=None):
    if not suggestion:
        return await ctx.send(
            "Usage: `!suggest your idea`"
        )

    with db_connect() as db:
        db.execute(
            "INSERT INTO suggestions(user_id, suggestion, created_at) VALUES (?, ?, ?)",
            (
                ctx.author.id,
                suggestion[:1000],
                datetime.now(timezone.utc).isoformat()
            )
        )

    await ctx.send(
        "💡 Your suggestion has been saved. Thank you!"
    )

@bot.command()
async def confess(ctx, *, confession=None):
    if not confession:
        return await ctx.send(
            "Usage: `!confess your message`"
        )

    try:
        await ctx.message.delete()
    except discord.HTTPException:
        pass

    await ctx.send(
        f"🤫 Anonymous-style confession:\n"
        f"{confession[:1000]}\n\n"
        "(Note: this is not guaranteed anonymous.)"
    )

@bot.command()
async def daily(ctx):
    today = datetime.now(timezone.utc).date().isoformat()

    xp, coins, last, streak, rep = user_data(ctx.author.id)

    if last == today:
        return await ctx.send(
            "⏰ You've already claimed today's reward. Come back tomorrow!"
        )

    yesterday = (
        datetime.now(timezone.utc).date()
    ).fromordinal(
        datetime.now(timezone.utc).date().toordinal() - 1
    ).isoformat()

    streak = streak + 1 if last == yesterday else 1

    reward = 100 + min(streak, 10) * 10

    with db_connect() as db:
        db.execute(
            "UPDATE galaxy_users SET coins=coins+?, last_daily=?, streak=? WHERE user_id=?",
            (reward, today, streak, ctx.author.id)
        )

    await ctx.send(
        f"🎁 You received **{reward} Galaxy Coins**! "
        f"Daily streak: **{streak}**"
    )

@bot.command()
async def level(ctx, member: discord.Member = None):
    member = member or ctx.author

    xp, coins, last, streak, rep = user_data(member.id)

    lvl = int((xp / 100) ** 0.5)

    await ctx.send(
        f"🌟 **{member.display_name}** — "
        f"Level **{lvl}** | XP: **{xp}**"
    )

@bot.command()
async def leaderboard(ctx):
    with db_connect() as db:
        rows = db.execute(
            "SELECT user_id, xp FROM galaxy_users ORDER BY xp DESC LIMIT 10"
        ).fetchall()

    if not rows:
        return await ctx.send(
            "No leaderboard data yet."
        )

    lines = [
        f"**{i}.** <@{uid}> — {xp} XP"
        for i, (uid, xp) in enumerate(rows, 1)
    ]

    await ctx.send(
        "🏆 **GALAXY XP LEADERBOARD**\n" + "\n".join(lines)
    )

@bot.command()
async def rep(ctx, member: discord.Member = None):
    if not member or member.bot or member.id == ctx.author.id:
        return await ctx.send(
            "Usage: `!rep @member` (not yourself or a bot)"
        )

    ensure_user(member.id)

    with db_connect() as db:
        db.execute(
            "UPDATE galaxy_users SET rep=rep+1 WHERE user_id=?",
            (member.id,)
        )

    await ctx.send(
        f"⭐ {member.mention} received reputation from {ctx.author.mention}!"
    )

@bot.command()
async def thanks(ctx, member: discord.Member = None):
    if not member:
        return await ctx.send(
            "Usage: `!thanks @member`"
        )

    await ctx.send(
        f"💚 Thanks, {member.mention}! Galaxy appreciates you."
    )

@bot.command()
async def profile(ctx, member: discord.Member = None):
    member = member or ctx.author

    xp, coins, last, streak, rep = user_data(member.id)

    lvl = int((xp / 100) ** 0.5)

    await ctx.send(
        f"🌌 **{member.display_name}'s Galaxy Profile**\n"
        f"Level: {lvl}\n"
        f"XP: {xp}\n"
        f"Coins: {coins}\n"
        f"Daily streak: {streak}\n"
        f"Reputation: {rep}"
    )

@bot.command()
async def streak(ctx, member: discord.Member = None):
    member = member or ctx.author

    xp, coins, last, count, rep = user_data(member.id)

    await ctx.send(
        f"🔥 {member.display_name}'s daily streak: **{count}** days."
    )

@bot.command()
async def achievements(ctx):
    xp, coins, last, streak_count, rep = user_data(ctx.author.id)

    achievements_list = []

    if xp >= 100:
        achievements_list.append("🌱 First 100 XP")

    if streak_count >= 7:
        achievements_list.append("🔥 7-day streak")

    if rep >= 5:
        achievements_list.append("⭐ 5 reputation")

    await ctx.send(
        "🏅 **Your achievements**\n"
        + (
            "\n".join(achievements_list)
            if achievements_list
            else "Keep chatting to unlock achievements!"
        )
    )

@bot.command()
async def missions(ctx):
    await ctx.send(
        "🎯 **Galaxy daily missions**\n"
        "• Chat with your community\n"
        "• Claim your daily reward with `!daily`\n"
        "• Help another member"
    )

@bot.command()
async def userinfo(ctx, member: discord.Member = None):
    member = member or ctx.author

    embed = discord.Embed(
        title=f"User Info: {member}",
        color=discord.Color.blurple()
    )

    embed.add_field(
        name="User ID",
        value=member.id
    )

    embed.add_field(
        name="Joined server",
        value=(
            member.joined_at.strftime("%Y-%m-%d")
            if member.joined_at
            else "Unknown"
        )
    )

    embed.set_thumbnail(
        url=member.display_avatar.url
    )

    await ctx.send(embed=embed)

@bot.command()
async def blackjack(ctx):
    player = random.randint(12, 21)
    dealer = random.randint(15, 22)

    result = (
        "You win!"
        if player <= 21 and (dealer > 21 or player > dealer)
        else (
            "It's a tie!"
            if player == dealer
            else "Dealer wins!"
        )
    )

    await ctx.send(
        f"🃏 Practice blackjack (no bets): "
        f"You: **{player}** | Dealer: **{dealer}**\n{result}"
    )

@bot.command()
async def shop(ctx):
    await ctx.send(
        "🛍️ Galaxy shop is coming soon! Save your coins with `!daily`."
    )

@bot.command()
async def event(ctx):
    await ctx.send(
        "🎉 Keep an eye on Galaxy announcements for upcoming events!"
    )

# ==========================================
# STARTUP - ALL PERSISTENT VIEWS
# ==========================================

@bot.event
async def on_ready():
    global views_registered

    if not views_registered:
        bot.add_view(TicketView())
        bot.add_view(TicketCloseView())
        bot.add_view(MiddlemanPanel())
        bot.add_view(SupportPanel())
        bot.add_view(VerifyView())

        views_registered = True

    with db_connect() as db:
        active = db.execute(
            "SELECT message_id FROM giveaways WHERE ended=0"
        ).fetchall()

    for (message_id,) in active:
        if message_id not in giveaway_views_registered:
            bot.add_view(
                GiveawayView(message_id),
                message_id=message_id
            )

            giveaway_views_registered.add(message_id)

    print(f"GalaxyBot online as {bot.user}")
    print(f"Claim roles loaded: {len(CLAIM_ROLE_IDS)}")
    print(f"Active giveaways restored: {len(active)}")
    print(f"Galaxy rank roles loaded: {len(RANK_ROLES)}")

    if not CLAIM_ROLE_IDS:
        print("WARNING: No CLAIM_ROLE_IDS configured!")

# ==========================================
# RUN
# ==========================================

if not TOKEN:
    raise RuntimeError(
        "DISCORD_TOKEN environment variable is missing!"
    )

threading.Thread(
    target=run_flask,
    daemon=True
).start()

bot.run(TOKEN)
