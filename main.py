
import os
import asyncio
import threading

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

CLAIM_ROLE_IDS = {
    int(role_id.strip())
    for role_id in os.getenv("CLAIM_ROLE_IDS", "").split(",")
    if role_id.strip().isdigit()
}

# ==========================================
# FLASK KEEP ALIVE
# ==========================================

app = Flask(__name__)

@app.route("/")
def home():
    return "GalaxyBot is online!"

def run_flask():
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8080"))
    )

# ==========================================
# DISCORD SETUP
# ==========================================

intents = discord.Intents.default()
intents.members = True
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents)

active_claims = {}

# ==========================================
# HELPERS
# ==========================================

def can_claim(member):
    return any(role.id in CLAIM_ROLE_IDS for role in member.roles)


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


async def send_log(guild, message):
    if not LOG_CHANNEL_ID:
        return

    channel = guild.get_channel(LOG_CHANNEL_ID)

    if channel:
        await channel.send(message)


def ticket_staff_overwrites(guild):
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(
            view_channel=False
        )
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


# ==========================================
# TICKET CLAIM BUTTON
# ==========================================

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
    async def claim(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button
    ):

        if not can_claim(interaction.user):
            return await interaction.response.send_message(
                "❌ You don't have permission to claim tickets.",
                ephemeral=True
            )

        channel_id = interaction.channel.id

        if channel_id in active_claims:
            return await interaction.response.send_message(
                "❌ This ticket is already claimed.",
                ephemeral=True
            )

        active_claims[channel_id] = {
            "user_id": interaction.user.id
        }

        button.disabled = True
        button.label = "Ticket Claimed"

        await interaction.response.edit_message(
            content=(
                f"🎫 **Ticket claimed by {interaction.user.mention}!**\n"
                "🔒 This ticket is now assigned to this staff member."
            ),
            view=self
        )

        await interaction.channel.send(
            f"🔒 {interaction.user.mention} has claimed this ticket."
        )

        await send_log(
            interaction.guild,
            f"🎫 {interaction.user.mention} claimed "
            f"{interaction.channel.mention}"
        )


# ==========================================
# CLOSE BUTTON
# ==========================================

class TicketCloseView(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Close Ticket",
        style=discord.ButtonStyle.danger,
        emoji="🔒",
        custom_id="galaxy_close_ticket"
    )
    async def close(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button
    ):

        creator_id = get_ticket_creator(interaction.channel)

        allowed = (
            interaction.user.id == creator_id
            or can_claim(interaction.user)
            or interaction.user.guild_permissions.manage_channels
        )

        if not allowed:
            return await interaction.response.send_message(
                "❌ You cannot close this ticket.",
                ephemeral=True
            )

        await interaction.response.send_message(
            "🔒 Ticket will close in 5 seconds."
        )

        await send_log(
            interaction.guild,
            f"🔒 Ticket {interaction.channel.name} closed by "
            f"{interaction.user}"
        )

        await asyncio.sleep(5)

        active_claims.pop(interaction.channel.id, None)

        try:
            await interaction.channel.delete(
                reason=f"Ticket closed by {interaction.user}"
            )
        except discord.HTTPException:
            pass


# ==========================================
# TICKET COUNTDOWN
# ==========================================

async def ticket_countdown(message, channel):

    for seconds in range(10, 0, -1):

        embed = discord.Embed(
            title="🌌 GALAXY TICKET",
            description=(
                "Your ticket has been created successfully!\n\n"
                "Our staff will assist you shortly.\n\n"
                "🔒 **Claiming is temporarily locked.**\n\n"
                f"⏳ Claiming unlocks in **{seconds} seconds**."
            ),
            color=discord.Color.orange()
        )

        embed.set_footer(
            text="GALAXY • Ticket Protection System"
        )

        try:
            await message.edit(
                content=None,
                embed=embed,
                view=TicketView(disabled=True)
            )
        except discord.HTTPException:
            return

        await asyncio.sleep(1)

    embed = discord.Embed(
        title="🌌 GALAXY TICKET",
        description=(
            "Your ticket is ready!\n\n"
            "Staff members can now claim this ticket.\n\n"
            "🎫 Click the button below to claim it."
        ),
        color=discord.Color.green()
    )

    embed.set_footer(
        text="GALAXY • Ticket Protection System"
    )

    try:
        await message.edit(
            content=None,
            embed=embed,
            view=TicketView(disabled=False)
        )

        await channel.send(
            "🔓 **The 10-second lock has ended. Staff can now claim this ticket!**"
        )

    except discord.HTTPException:
        pass


# ==========================================
# CREATE TICKET
# ==========================================

async def create_ticket(interaction, ticket_type):

    guild = interaction.guild

    category_id = (
        MM_CATEGORY_ID
        if ticket_type == "Middleman"
        else SUPPORT_CATEGORY_ID
    )

    category = guild.get_channel(category_id)

    if not isinstance(category, discord.CategoryChannel):
        return await interaction.response.send_message(
            "❌ Ticket category not found. Check your category ID in Render.",
            ephemeral=True
        )

    for channel in category.text_channels:
        if (
            get_ticket_creator(channel) == interaction.user.id
            and is_ticket(channel)
        ):
            return await interaction.response.send_message(
                f"❌ You already have a {ticket_type} ticket open: "
                f"{channel.mention}",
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

    prefix = "gms" if ticket_type == "Middleman" else "support"

    channel = await guild.create_text_channel(
        name=f"{prefix}-{interaction.user.name}".lower().replace(" ", "-")[:90],
        category=category,
        overwrites=overwrites,
        topic=(
            f"GALAXY_TICKET | type={ticket_type} | "
            f"creator={interaction.user.id}"
        )
    )

    await interaction.response.send_message(
        f"✅ Your ticket has been created: {channel.mention}",
        ephemeral=True
    )

    # Send the ticket notification with a disabled claim button.
    embed = discord.Embed(
        title=f"🌌 GALAXY {ticket_type.upper()} TICKET",
        description=(
            f"Welcome {interaction.user.mention}!\n\n"
            "Thank you for contacting Galaxy.\n"
            "Our team will assist you shortly.\n\n"
            f"**Ticket type:** {ticket_type}\n"
            "Please explain what you need help with."
        ),
        color=discord.Color.blurple()
    )

    embed.set_footer(
        text="GALAXY • Professional Trading Services"
    )

    notification = await channel.send(
        content=interaction.user.mention,
        embed=embed,
        view=TicketView(disabled=True)
    )

    # Send the close button separately.
    await channel.send(
        view=TicketCloseView()
    )

    # Start the visible 10-second countdown.
    asyncio.create_task(
        ticket_countdown(notification, channel)
    )

    await send_log(
        guild,
        f"📩 New {ticket_type} ticket: {channel.mention} | "
        f"Created by {interaction.user.mention}"
    )


# ==========================================
# MIDDLEMAN PANEL
# ==========================================

class MiddlemanPanel(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Request Middleman",
        style=discord.ButtonStyle.primary,
        emoji="🤝",
        custom_id="galaxy_middleman_panel"
    )
    async def open_mm(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button
    ):
        await create_ticket(interaction, "Middleman")


# ==========================================
# SUPPORT PANEL
# ==========================================

class SupportPanel(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Open Support Ticket",
        style=discord.ButtonStyle.primary,
        emoji="🎧",
        custom_id="galaxy_support_panel"
    )
    async def open_support(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button
    ):
        await create_ticket(interaction, "Support")


# ==========================================
# SETUP PANELS COMMAND
# ==========================================

@bot.command()
@commands.has_permissions(administrator=True)
async def galaxysetup(ctx):

    mm_channel = ctx.guild.get_channel(MM_PANEL_CHANNEL_ID)
    support_channel = ctx.guild.get_channel(SUPPORT_PANEL_CHANNEL_ID)

    if not mm_channel or not support_channel:
        return await ctx.send(
            "❌ One or both panel channel IDs are incorrect."
        )

    mm_embed = discord.Embed(
        title="🌌 GALAXY MIDDLEMAN SERVICES",
        description=(
            "Welcome to Galaxy Middleman Services!\n\n"
            "Need a trusted middleman for your trade?\n"
            "Click below to open a private Middleman ticket.\n\n"
            "✦ Professional service\n"
            "✦ Dedicated staff\n"
            "✦ Private ticket support"
        ),
        color=discord.Color.blurple()
    )

    mm_embed.set_footer(
        text="GALAXY • Middleman Services"
    )

    support_embed = discord.Embed(
        title="🌌 GALAXY SUPPORT CENTER",
        description=(
            "Need assistance?\n\n"
            "Open a private support ticket for questions, "
            "reports, or server assistance.\n\n"
            "✦ Friendly support team\n"
            "✦ Private assistance\n"
            "✦ Dedicated support"
        ),
        color=discord.Color.blurple()
    )

    support_embed.set_footer(
        text="GALAXY • Support Center"
    )

    await mm_channel.send(
        embed=mm_embed,
        view=MiddlemanPanel()
    )

    await support_channel.send(
        embed=support_embed,
        view=SupportPanel()
    )

    await ctx.send(
        "✅ Galaxy Middleman and Support panels have been posted!"
    )


# ==========================================
# !CLOSE COMMAND
# ==========================================

@bot.command()
async def close(ctx):

    if not is_ticket(ctx.channel):
        return await ctx.send(
            "❌ This command only works inside a ticket."
        )

    creator_id = get_ticket_creator(ctx.channel)

    allowed = (
        ctx.author.id == creator_id
        or can_claim(ctx.author)
        or ctx.author.guild_permissions.manage_channels
    )

    if not allowed:
        return await ctx.send(
            "❌ You cannot close this ticket."
        )

    await ctx.send(
        "🔒 Closing ticket in 5 seconds..."
    )

    await send_log(
        ctx.guild,
        f"🔒 Ticket {ctx.channel.name} closed by {ctx.author}"
    )

    await asyncio.sleep(5)

    active_claims.pop(ctx.channel.id, None)

    try:
        await ctx.channel.delete(
            reason=f"Closed by {ctx.author}"
        )
    except discord.HTTPException:
        pass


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
    async def join(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button
    ):

        guild = interaction.guild
        member = guild.get_member(self.target_id)
        role = guild.get_role(CLIENT_ROLE_ID)

        if not member or not role:
            return await interaction.response.send_message(
                "❌ Member or Client role not found.",
                ephemeral=True
            )

        if not guild.me.guild_permissions.manage_roles:
            return await interaction.response.send_message(
                "❌ The bot needs Manage Roles permission.",
                ephemeral=True
            )

        if role >= guild.me.top_role:
            return await interaction.response.send_message(
                "❌ Move the bot role above the Client role.",
                ephemeral=True
            )

        await member.add_roles(
            role,
            reason="Joined Galaxy"
        )

        await interaction.response.send_message(
            f"✅ {member.mention} has received the Client role!",
            ephemeral=True
        )

    @discord.ui.button(
        label="LEAVE",
        style=discord.ButtonStyle.danger,
        emoji="🚪"
    )
    async def leave(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button
    ):

        if interaction.user.id != OWNER_ID:
            return await interaction.response.send_message(
                "❌ Only the Galaxy Owner can use this button.",
                ephemeral=True
            )

        member = interaction.guild.get_member(self.target_id)

        if not member:
            return await interaction.response.send_message(
                "❌ Member not found.",
                ephemeral=True
            )

        if not interaction.guild.me.guild_permissions.kick_members:
            return await interaction.response.send_message(
                "❌ The bot needs Kick Members permission.",
                ephemeral=True
            )

        if member.top_role >= interaction.guild.me.top_role:
            return await interaction.response.send_message(
                "❌ The bot's highest role must be above the target's highest role.",
                ephemeral=True
            )

        await member.kick(
            reason="Galaxy Owner action"
        )

        await interaction.response.send_message(
            "✅ Member has been removed.",
            ephemeral=True
        )


@bot.command()
async def jeff(ctx, member: discord.Member = None):

    if not member:
        return await ctx.send(
            "Usage: `!jeff @user`"
        )

    mm_channel = (
        f"<#{MM_PANEL_CHANNEL_ID}>"
        if MM_PANEL_CHANNEL_ID
        else "request-a-middleman"
    )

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

    await ctx.send(
        embed=embed,
        view=JeffView(member)
    )


# ==========================================
# STARTUP
# ==========================================

@bot.event
async def setup_hook():

    bot.add_view(TicketView())
    bot.add_view(TicketCloseView())
    bot.add_view(MiddlemanPanel())
    bot.add_view(SupportPanel())


@bot.event
async def on_ready():

    print(f"GalaxyBot online as {bot.user}")
    print(f"Claim roles loaded: {len(CLAIM_ROLE_IDS)}")

    if len(CLAIM_ROLE_IDS) == 0:
        print("WARNING: No CLAIM_ROLE_IDS configured!")


# ==========================================
# RUN BOT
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
