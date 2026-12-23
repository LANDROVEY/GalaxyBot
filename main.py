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
# ENVIRONMENT VARIABLES
# ==========================================

TOKEN = os.getenv("DISCORD_TOKEN")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
CLIENT_ROLE_ID = int(os.getenv("CLIENT_ROLE_ID", "0"))
LOG_CHANNEL_ID = int(os.getenv("LOG_CHANNEL_ID", "0"))

MM_PANEL_CHANNEL_ID = int(os.getenv("MM_PANEL_CHANNEL_ID", "0"))
SUPPORT_PANEL_CHANNEL_ID = int(os.getenv("SUPPORT_PANEL_CHANNEL_ID", "0"))

MM_CATEGORY_ID = int(os.getenv("MM_CATEGORY_ID", "0"))
SUPPORT_CATEGORY_ID = int(os.getenv("SUPPORT_CATEGORY_ID", "0"))

TICKET_CLAIM_CHANNEL_ID = int(
    os.getenv("TICKET_CLAIM_CHANNEL_ID", "1585013186850062428")
)

CLAIM_ROLE_IDS = {
    int(role_id.strip())
    for role_id in os.getenv("CLAIM_ROLE_IDS", "").split(",")
    if role_id.strip().isdigit()
}

DB_PATH = os.getenv("GALAXY_DB_PATH", "galaxy.sqlite3")

# ==========================================
# FLASK KEEP ALIVE
# ==========================================

app = Flask(__name__)

@app.route("/")
def home():
    return "GalaxyBot is online!"

def run_flask():
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8080")))

# ==========================================
# DATABASE (GIVEAWAYS)
# ==========================================

def db_connect():
    connection = sqlite3.connect(DB_PATH)
    connection.execute("PRAGMA journal_mode=WAL")
    return connection

def init_database():
    with db_connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS giveaways (
                message_id INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL,
                guild_id INTEGER NOT NULL,
                prize TEXT NOT NULL,
                host_id INTEGER NOT NULL,
                ended INTEGER NOT NULL DEFAULT 0,
                winner_id INTEGER,
                created_at TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS giveaway_entries (
                message_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                PRIMARY KEY (message_id, user_id)
            )
        """)

init_database()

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

# ==========================================
# HELPERS
# ==========================================

def can_claim(member):
    return any(role.id in CLAIM_ROLE_IDS for role in getattr(member, "roles", []))

def is_ticket(channel):
    return (
        isinstance(channel, discord.TextChannel)
        and channel.topic
        and channel.topic.startswith("GALAXY_TICKET")
    )

def get_ticket_creator(channel):
    if not channel.topic:
        return None
    for part in channel.topic.split("|"):
        part = part.strip()
        if part.startswith("creator="):
            try:
                return int(part.split("=", 1)[1])
            except ValueError:
                return None
    return None

def can_close(member):
    return can_claim(member) or member.guild_permissions.manage_channels

async def send_log(guild, message):
    if not LOG_CHANNEL_ID:
        return
    channel = guild.get_channel(LOG_CHANNEL_ID)
    if channel:
        await channel.send(message)

def ticket_staff_overwrites(guild):
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False)
    }
    for role_id in CLAIM_ROLE_IDS:
        role = guild.get_role(role_id)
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
    if match:
        user_id = int(match.group(1))
    elif value.isdigit():
        user_id = int(value)
    else:
        user_id = None
    if user_id:
        member = guild.get_member(user_id)
        if member:
            return member
        try:
            return await guild.fetch_member(user_id)
        except (discord.NotFound, discord.HTTPException):
            return None
    for member in guild.members:
        if (
            member.name.lower() == value.lower()
            or member.display_name.lower() == value.lower()
            or str(member) == value
        ):
            return member
    return None

# ==========================================
# TICKET EMBED
# ==========================================

def create_ticket_embed(
    ticket_type, creator, other_member=None, giving=None,
    receiving=None, seconds=None, claimed_by=None
):
    description = (
        "✦ **MIDDLEMAN SERVICES**\nA new trade request has been created."
        if ticket_type == "Middleman"
        else "✦ **SUPPORT CENTER**\nA new support request has been created."
    )
    embed = discord.Embed(
        title="🌌 GALAXY",
        description=description,
        color=discord.Color.from_rgb(88, 101, 242)
    )
    if other_member:
        embed.add_field(
            name="👥 TRADE PARTICIPANTS",
            value=f"**Trader 1:** {creator.mention}\n**Trader 2:** {other_member.mention}",
            inline=False
        )
        embed.add_field(name="📦 WHAT THEY'RE GIVING", value=(giving or "Not provided")[:1024], inline=False)
        embed.add_field(name="🎁 WHAT THEY'RE RECEIVING", value=(receiving or "Not provided")[:1024], inline=False)
    else:
        embed.add_field(name="👤 TICKET CREATOR", value=creator.mention, inline=False)

    if claimed_by:
        status = f"🔒 **Claimed by {claimed_by.mention}**"
    elif seconds is not None:
        status = f"🔒 Claiming is locked for **{seconds} seconds**.\nThe button will unlock automatically."
    else:
        status = "🟢 **Ready for an authorized staff member to claim.**"
    embed.add_field(name="🎫 TICKET STATUS", value=status, inline=False)
    embed.set_footer(text="GALAXY • TRUSTED TRADING SERVICES")
    return embed

# ==========================================
# CLAIM BUTTON
# ==========================================

class TicketView(discord.ui.View):
    def __init__(self, disabled=False):
        super().__init__(timeout=None)
        self.claim.disabled = disabled

    @discord.ui.button(
        label="Claim Ticket", style=discord.ButtonStyle.primary,
        emoji="🎫", custom_id="galaxy_claim_ticket"
    )
    async def claim(self, interaction, button):
        if not can_claim(interaction.user):
            return await interaction.response.send_message(
                "❌ You don't have permission to claim tickets.", ephemeral=True
            )
        match = re.search(r"<#(\d+)>", interaction.message.content or "")
        if not match:
            return await interaction.response.send_message(
                "❌ I couldn't find the original ticket.", ephemeral=True
            )
        ticket_id = int(match.group(1))
        if ticket_id in active_claims:
            return await interaction.response.send_message(
                "❌ This ticket has already been claimed.", ephemeral=True
            )
        ticket_channel = interaction.guild.get_channel(ticket_id)
        if not ticket_channel:
            return await interaction.response.send_message(
                "❌ The original ticket no longer exists.", ephemeral=True
            )
        active_claims[ticket_id] = interaction.user.id
        button.disabled = True
        button.label = "Ticket Claimed"
        button.style = discord.ButtonStyle.success
        embed = discord.Embed.from_dict(interaction.message.embeds[0].to_dict())
        for index, field in enumerate(embed.fields):
            if field.name == "🎫 TICKET STATUS":
                embed.set_field_at(
                    index, name="🎫 TICKET STATUS",
                    value=f"🔒 **Claimed by {interaction.user.mention}**",
                    inline=False
                )
                break
        await interaction.response.edit_message(embed=embed, view=self)
        await ticket_channel.send(f"🔒 {interaction.user.mention} has claimed this ticket.")
        await send_log(interaction.guild, f"🎫 {interaction.user.mention} claimed {ticket_channel.mention}")

# ==========================================
# CLOSE BUTTON - STAFF ONLY
# ==========================================

class TicketCloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Close Ticket", style=discord.ButtonStyle.danger,
        emoji="🔒", custom_id="galaxy_close_ticket"
    )
    async def close(self, interaction, button):
        if not can_close(interaction.user):
            return await interaction.response.send_message(
                "❌ Only authorized Galaxy staff can close tickets.", ephemeral=True
            )
        await interaction.response.send_message("🔒 Ticket will close in 5 seconds.")
        await send_log(interaction.guild, f"🔒 Ticket {interaction.channel.name} closed by {interaction.user}")
        await asyncio.sleep(5)
        active_claims.pop(interaction.channel.id, None)
        try:
            await interaction.channel.delete(reason=f"Ticket closed by {interaction.user}")
        except discord.HTTPException:
            pass

# ==========================================
# CLAIM NOTIFICATION COUNTDOWN
# ==========================================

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
    if ticket_channel.id in active_claims:
        return
    embed = create_ticket_embed(ticket_type, creator, other_member, giving, receiving)
    try:
        await message.edit(embed=embed, view=TicketView(disabled=False))
        await ticket_channel.send("🔓 **Claiming is now unlocked! Staff can claim this ticket.**")
    except discord.HTTPException:
        pass

# ==========================================
# CREATE TICKET
# ==========================================

async def create_ticket(interaction, ticket_type, other_member=None, giving=None, receiving=None):
    guild = interaction.guild
    if guild is None:
        return await interaction.response.send_message("❌ This can only be used inside a server.", ephemeral=True)

    category_id = MM_CATEGORY_ID if ticket_type == "Middleman" else SUPPORT_CATEGORY_ID
    category = guild.get_channel(category_id)
    if not isinstance(category, discord.CategoryChannel):
        return await interaction.response.send_message("❌ Ticket category not found. Check your category ID.", ephemeral=True)

    claim_channel = guild.get_channel(TICKET_CLAIM_CHANNEL_ID)
    if not isinstance(claim_channel, discord.TextChannel):
        return await interaction.response.send_message("❌ Ticket claim channel not found. Check its ID.", ephemeral=True)

    for existing in category.text_channels:
        if get_ticket_creator(existing) == interaction.user.id and is_ticket(existing):
            return await interaction.response.send_message(f"❌ You already have a ticket open: {existing.mention}", ephemeral=True)

    overwrites = ticket_staff_overwrites(guild)
    overwrites[interaction.user] = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, read_message_history=True,
        attach_files=True, embed_links=True
    )
    if other_member:
        overwrites[other_member] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True,
            attach_files=True, embed_links=True
        )

    prefix = "gms" if ticket_type == "Middleman" else "support"
    channel_name = f"{prefix}-{interaction.user.name}".lower().replace(" ", "-")[:90]

    await interaction.response.defer(ephemeral=True)
    ticket_channel = await guild.create_text_channel(
        name=channel_name, category=category, overwrites=overwrites,
        topic=f"GALAXY_TICKET | type={ticket_type} | creator={interaction.user.id}"
    )
    await interaction.followup.send(f"✅ Your ticket has been created: {ticket_channel.mention}", ephemeral=True)

    embed = create_ticket_embed(ticket_type, interaction.user, other_member, giving, receiving, seconds=10)
    mentions = interaction.user.mention
    if other_member:
        mentions += f" {other_member.mention}"
    await ticket_channel.send(content=mentions, embed=embed, view=TicketCloseView())

    notification = await claim_channel.send(
        content=f"🎫 **NEW {ticket_type.upper()} TICKET**\nTicket: {ticket_channel.mention}\nCreated by: {interaction.user.mention}",
        embed=embed, view=TicketView(disabled=True)
    )
    asyncio.create_task(ticket_countdown(
        notification, ticket_channel, ticket_type, interaction.user,
        other_member, giving, receiving
    ))
    await send_log(guild, f"📩 New {ticket_type} ticket: {ticket_channel.mention} | Created by {interaction.user.mention}")

# ==========================================
# MIDDLEMAN FORM AND PANELS
# ==========================================

class MiddlemanModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Galaxy Middleman Request", timeout=300)
        self.other_user = discord.ui.TextInput(
            label="Other Trader", placeholder="Enter @mention, user ID, or exact username",
            required=True, max_length=100
        )
        self.giving = discord.ui.TextInput(
            label="What are you giving?", placeholder="Describe what you're trading away...",
            required=True, style=discord.TextStyle.paragraph, max_length=1000
        )
        self.receiving = discord.ui.TextInput(
            label="What are you getting?", placeholder="Describe what you're receiving...",
            required=True, style=discord.TextStyle.paragraph, max_length=1000
        )
        self.add_item(self.other_user)
        self.add_item(self.giving)
        self.add_item(self.receiving)

    async def on_submit(self, interaction):
        other_member = await find_member(interaction.guild, self.other_user.value)
        if not other_member:
            return await interaction.response.send_message("❌ I couldn't find that user. Try their @mention or ID.", ephemeral=True)
        if other_member.id == interaction.user.id:
            return await interaction.response.send_message("❌ You cannot trade with yourself.", ephemeral=True)
        if other_member.bot:
            return await interaction.response.send_message("❌ You cannot select a bot as the other trader.", ephemeral=True)
        await create_ticket(interaction, "Middleman", other_member, self.giving.value, self.receiving.value)

class MiddlemanPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Request Middleman", style=discord.ButtonStyle.primary, emoji="🤝", custom_id="galaxy_middleman_panel")
    async def open_mm(self, interaction, button):
        await interaction.response.send_modal(MiddlemanModal())

class SupportPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Open Support Ticket", style=discord.ButtonStyle.primary, emoji="🎧", custom_id="galaxy_support_panel")
    async def open_support(self, interaction, button):
        await create_ticket(interaction, "Support")

# ==========================================
# GIVEAWAYS - PERSISTENT SQLITE STORAGE
# ==========================================

def giveaway_embed(prize, host_id, entry_count, ended=False, winner_id=None):
    embed = discord.Embed(
        title="🌌 GALAXY GIVEAWAY",
        description=f"**Prize:** {prize}\n\n"
                    f"**Hosted by:** <@{host_id}>\n"
                    f"**Entries:** {entry_count}\n\n"
                    + ("🏁 **GIVEAWAY ENDED**" if ended else "Press **Enter Giveaway** to join!"),
        color=discord.Color.from_rgb(125, 75, 220)
    )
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

    async def update_giveaway(self, interaction, entering):
        with db_connect() as db:
            row = db.execute(
                "SELECT prize, host_id, ended FROM giveaways WHERE message_id=?",
                (self.message_id,)
            ).fetchone()
            if not row or row[2]:
                return await interaction.response.send_message("This giveaway has already ended.", ephemeral=True)

            if entering:
                db.execute(
                    "INSERT OR IGNORE INTO giveaway_entries(message_id, user_id) VALUES (?, ?)",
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

    @discord.ui.button(label="Enter Giveaway", style=discord.ButtonStyle.success, emoji="🎉")
    async def enter(self, interaction, button):
        await self.update_giveaway(interaction, True)

    @discord.ui.button(label="Leave Giveaway", style=discord.ButtonStyle.secondary, emoji="↩️")
    async def leave(self, interaction, button):
        await self.update_giveaway(interaction, False)

async def finish_giveaway(channel, message, row):
    message_id, prize, host_id = row
    with db_connect() as db:
        entrants = [
            item[0] for item in db.execute(
                "SELECT user_id FROM giveaway_entries WHERE message_id=?",
                (message_id,)
            ).fetchall()
        ]
        winner_id = random.choice(entrants) if entrants else None
        db.execute(
            "UPDATE giveaways SET ended=1, winner_id=? WHERE message_id=?",
            (winner_id, message_id)
        )
        count = len(entrants)

    try:
        await message.edit(
            embed=giveaway_embed(prize, host_id, count, ended=True, winner_id=winner_id),
            view=None
        )
    except discord.HTTPException:
        pass

    if winner_id:
        await channel.send(f"🎉 Congratulations <@{winner_id}>! You won **{prize}**!")
        await send_log(channel.guild, f"🎉 Giveaway ended in {channel.mention}. Winner: <@{winner_id}> — Prize: **{prize}**")
    else:
        await channel.send(f"Giveaway for **{prize}** ended with no entries.")
        await send_log(channel.guild, f"Giveaway ended in {channel.mention} with no entries.")

# ==========================================
# !GIVEAWAY AND !ENDGIVEAWAY - STAFF ONLY
# ==========================================

@bot.command()
async def giveaway(ctx, *, prize: str = None):
    if not can_claim(ctx.author):
        return await ctx.send("❌ Only authorized Galaxy staff can start giveaways.")
    if not prize:
        return await ctx.send("Usage: `!giveaway Kitsune`")
    prize = prize.strip()[:200]
    embed = giveaway_embed(prize, ctx.author.id, 0)
    message = await ctx.send(embed=embed)
    with db_connect() as db:
        db.execute(
            "INSERT INTO giveaways(message_id, channel_id, guild_id, prize, host_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (message.id, ctx.channel.id, ctx.guild.id, prize, ctx.author.id, datetime.now(timezone.utc).isoformat())
        )
    view = GiveawayView(message.id)
    await message.edit(view=view)
    giveaway_views_registered.add(message.id)
    bot.add_view(GiveawayView(message.id), message_id=message.id)
    await ctx.send(f"✅ Giveaway created for **{prize}**!")

@bot.command()
async def endgiveaway(ctx):
    if not can_claim(ctx.author):
        return await ctx.send("❌ Only authorized Galaxy staff can end giveaways.")
    with db_connect() as db:
        row = db.execute(
            "SELECT message_id, prize, host_id FROM giveaways WHERE channel_id=? AND ended=0 ORDER BY created_at DESC LIMIT 1",
            (ctx.channel.id,)
        ).fetchone()
    if not row:
        return await ctx.send("❌ There isn't an active Galaxy giveaway in this channel.")
    try:
        giveaway_message = await ctx.channel.fetch_message(row[0])
    except discord.NotFound:
        with db_connect() as db:
            db.execute("UPDATE giveaways SET ended=1 WHERE message_id=?", (row[0],))
        return await ctx.send("❌ I couldn't find the giveaway message, so I marked it as ended.")
    await finish_giveaway(ctx.channel, giveaway_message, row)

# ==========================================
# !ADD COMMAND
# ==========================================

@bot.command()
async def add(ctx, member: discord.Member = None):
    if not is_ticket(ctx.channel):
        return await ctx.send("❌ This command only works inside a Galaxy ticket.")
    if not member:
        return await ctx.send("Usage: `!add @user`")
    if not can_close(ctx.author):
        return await ctx.send("❌ Only authorized Galaxy staff can add people.")
    if member.bot:
        return await ctx.send("❌ You cannot add a bot.")
    permissions = ctx.channel.overwrites_for(member)
    if permissions.view_channel is True:
        return await ctx.send(f"❌ {member.mention} already has access.")
    await ctx.channel.set_permissions(
        member, view_channel=True, send_messages=True,
        read_message_history=True, attach_files=True, embed_links=True
    )
    await ctx.send(f"✅ {member.mention} has been added to this ticket!")
    await send_log(ctx.guild, f"➕ {member.mention} added to {ctx.channel.mention} by {ctx.author.mention}")

# ==========================================
# GALAXY SETUP
# ==========================================

@bot.command()
@commands.has_permissions(administrator=True)
async def galaxysetup(ctx):
    mm_channel = ctx.guild.get_channel(MM_PANEL_CHANNEL_ID)
    support_channel = ctx.guild.get_channel(SUPPORT_PANEL_CHANNEL_ID)
    if not isinstance(mm_channel, discord.TextChannel) or not isinstance(support_channel, discord.TextChannel):
        return await ctx.send("❌ One or both panel channel IDs are incorrect.")
    mm_embed = discord.Embed(
        title="🌌 GALAXY MIDDLEMAN SERVICES",
        description="Welcome to Galaxy Middleman Services!\n\nNeed a trusted middleman for your trade?\nClick below to open a private Middleman ticket.\n\n✦ Professional service\n✦ Dedicated staff\n✦ Private ticket support",
        color=discord.Color.blurple()
    )
    mm_embed.set_footer(text="GALAXY • Middleman Services")
    support_embed = discord.Embed(
        title="🌌 GALAXY SUPPORT CENTER",
        description="Need assistance?\n\nOpen a private support ticket for questions, reports, or server assistance.\n\n✦ Friendly support team\n✦ Private assistance\n✦ Dedicated support",
        color=discord.Color.blurple()
    )
    support_embed.set_footer(text="GALAXY • Support Center")
    await mm_channel.send(embed=mm_embed, view=MiddlemanPanel())
    await support_channel.send(embed=support_embed, view=SupportPanel())
    await ctx.send("✅ Galaxy Middleman and Support panels have been posted!")

# ==========================================
# !CLOSE COMMAND - STAFF ONLY
# ==========================================

@bot.command()
async def close(ctx):
    if not is_ticket(ctx.channel):
        return await ctx.send("❌ This command only works inside a ticket.")
    if not can_close(ctx.author):
        return await ctx.send("❌ Only authorized Galaxy staff can close tickets.")
    await ctx.send("🔒 Closing ticket in 5 seconds...")
    await send_log(ctx.guild, f"🔒 Ticket {ctx.channel.name} closed by {ctx.author}")
    await asyncio.sleep(5)
    active_claims.pop(ctx.channel.id, None)
    try:
        await ctx.channel.delete(reason=f"Closed by {ctx.author}")
    except discord.HTTPException:
        pass

# ==========================================
# JEFF COMMAND - STAFF ONLY
# ==========================================

class JeffView(discord.ui.View):
    def __init__(self, target):
        super().__init__(timeout=None)
        self.target_id = target.id

    @discord.ui.button(label="JOIN US", style=discord.ButtonStyle.success, emoji="🌌")
    async def join(self, interaction, button):
        if interaction.user.id != self.target_id:
            return await interaction.response.send_message("❌ Only the mentioned member can use this button.", ephemeral=True)
        guild = interaction.guild
        member = guild.get_member(self.target_id)
        role = guild.get_role(CLIENT_ROLE_ID)
        if not member or not role:
            return await interaction.response.send_message("❌ Member or Client role not found.", ephemeral=True)
        if not guild.me.guild_permissions.manage_roles:
            return await interaction.response.send_message("❌ The bot needs Manage Roles permission.", ephemeral=True)
        if role >= guild.me.top_role:
            return await interaction.response.send_message("❌ Move the bot role above the Client role.", ephemeral=True)
        try:
            await member.add_roles(role, reason="Joined Galaxy")
        except discord.Forbidden:
            return await interaction.response.send_message("❌ I cannot assign that role. Check my role position and permissions.", ephemeral=True)
        await interaction.response.send_message(f"✅ {member.mention} has received the Client role!", ephemeral=True)

    @discord.ui.button(label="LEAVE", style=discord.ButtonStyle.danger, emoji="🚪")
    async def leave(self, interaction, button):
        if interaction.user.id != self.target_id:
            return await interaction.response.send_message("❌ Only the mentioned member can use this button.", ephemeral=True)
        member = interaction.guild.get_member(self.target_id)
        if not member:
            return await interaction.response.send_message("❌ Member not found.", ephemeral=True)
        if not interaction.guild.me.guild_permissions.kick_members:
            return await interaction.response.send_message("❌ The bot needs Kick Members permission.", ephemeral=True)
        if member.top_role >= interaction.guild.me.top_role:
            return await interaction.response.send_message("❌ The bot's highest role must be above the target's highest role.", ephemeral=True)
        try:
            await member.kick(reason="Member selected LEAVE on Galaxy invitation")
        except discord.Forbidden:
            return await interaction.response.send_message("❌ I couldn't remove that member. Check my Kick Members permission and role position.", ephemeral=True)
        await interaction.response.send_message("✅ You have been removed from the server.", ephemeral=True)

@bot.command()
async def jeff(ctx, member: discord.Member = None):
    if not can_claim(ctx.author):
        return await ctx.send("❌ Only authorized Galaxy staff can use this command.")
    if not member:
        return await ctx.send("Usage: `!jeff @user`")
    mm_channel = f"<#{MM_PANEL_CHANNEL_ID}>" if MM_PANEL_CHANNEL_ID else "request-a-middleman"
    embed = discord.Embed(
        title="💔 You just got scammed by Jeff...",
        description=(
            "We feel you. Jeff has scammed a LOT of traders lately.\n"
            "The worst part? It was 100% preventable.\n\n"
            "Every trade done with a Galaxy middleman is protected —\n"
            "we hold both sides so scammers like Jeff can't win.\n\n"
            "Join Galaxy's MM Service:\n"
            "✔ Trusted and vouched staff\n"
            "✔ 400+ trades completed\n"
            "✔ Available 24/7\n\n"
            f"▸・{mm_channel} — don't let Jeff scam you twice. ✦"
        ),
        color=discord.Color.red()
    )
    await ctx.send(embed=embed, view=JeffView(member))

# ==========================================
# STARTUP
# ==========================================

@bot.event
async def on_ready():
    global views_registered
    if not views_registered:
        bot.add_view(TicketView())
        bot.add_view(TicketCloseView())
        bot.add_view(MiddlemanPanel())
        bot.add_view(SupportPanel())
        views_registered = True

    # Restore persistent buttons for every giveaway that is still active.
    with db_connect() as db:
        active_giveaways = db.execute(
            "SELECT message_id FROM giveaways WHERE ended=0"
        ).fetchall()
    for (message_id,) in active_giveaways:
        if message_id not in giveaway_views_registered:
            bot.add_view(GiveawayView(message_id), message_id=message_id)
            giveaway_views_registered.add(message_id)

    print(f"GalaxyBot online as {bot.user}")
    print(f"Claim roles loaded: {len(CLAIM_ROLE_IDS)}")
    print(f"Ticket claim channel: {TICKET_CLAIM_CHANNEL_ID}")
    print(f"Active giveaways restored: {len(active_giveaways)}")
    if not CLAIM_ROLE_IDS:
        print("WARNING: No CLAIM_ROLE_IDS configured!")

# ==========================================
# RUN BOT
# ==========================================

if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN environment variable is missing!")

threading.Thread(target=run_flask, daemon=True).start()
bot.run(TOKEN)
