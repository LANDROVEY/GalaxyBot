import discord
from discord.ext import commands
import os
import time
from flask import Flask
from threading import Thread
from datetime import datetime

# --- KEEP ALIVE SECTION ---
app = Flask('')

@app.route('/')
def home():
    return "Bot is Alive!"

def run():
    app.run(host='0.0.0.0', port=8080)

def keep_alive():
    t = Thread(target=run)
    t.start()
# ---------------------------

# --- CONFIGURATION ---
TOKEN = os.getenv('DISCORD_TOKEN')
LOG_CHANNEL_ID = int(os.getenv('LOG_CHANNEL_ID', 0))  # <--- SET THIS ENV VAR TO YOUR LOGS CHANNEL ID

try:
    CLIENT_ROLE_ID = int(os.getenv('CLIENT_ROLE_ID'))
except (TypeError, ValueError):
    CLIENT_ROLE_ID = 0

intents = discord.Intents.default()
intents.members = True
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents)

# Data store: {channel_id: {"created": timestamp, "claimed": timestamp, "staff": user_id}}
ticket_data = {}

# --- JEFF COMMAND ---
@bot.command(name="jeff")
async def jeff(ctx, member: discord.Member):
    """The jeff command: Mentions a user with a specific message."""
    await ctx.send(f"{member.mention} has been Jeff-ed! ⚡")


# --- TICKET SYSTEM LOGIC ---

class TicketCloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Close Ticket", style=discord.ButtonStyle.danger, custom_id="close_ticket")
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = interaction.channel

        # Optional permission check: only staff with the role or admins can close
        if CLIENT_ROLE_ID and not (
            interaction.user.guild_permissions.administrator
            or any(role.id == CLIENT_ROLE_ID for role in interaction.user.roles)
        ):
            await interaction.response.send_message(
                "You don't have permission to close this ticket.", ephemeral=True
            )
            return

        await interaction.response.send_message("Closing ticket...", ephemeral=True)

        # Log the close event
        data = ticket_data.get(channel.id, {})
        if LOG_CHANNEL_ID:
            log_channel = bot.get_channel(LOG_CHANNEL_ID)
            if log_channel:
                embed = discord.Embed(
                    title="Ticket Closed",
                    color=discord.Color.red(),
                    timestamp=datetime.utcnow()
                )
                embed.add_field(name="Channel", value=channel.name, inline=True)
                embed.add_field(name="Closed By", value=interaction.user.mention, inline=True)
                if data.get("created"):
                    embed.add_field(name="Created", value=data["created"], inline=False)
                if data.get("claimed"):
                    embed.add_field(name="Claimed", value=data["claimed"], inline=False)
                if data.get("staff"):
                    embed.add_field(name="Claimed By", value=f"<@{data['staff']}>", inline=False)
                await log_channel.send(embed=embed)

        # Clean up and delete the channel
        ticket_data.pop(channel.id, None)
        await channel.delete(reason="Ticket closed")


class TicketView(discord.ui.View):
    """Persistent view for creating tickets."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Open Ticket",
        style=discord.ButtonStyle.primary,
        custom_id="open_ticket"
    )
    async def open_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        user = interaction.user

        # Prevent duplicate tickets
        for ch in guild.text_channels:
            if ch.name == f"ticket-{user.id}":
                await interaction.response.send_message(
                    f"You already have an open ticket: {ch.mention}", ephemeral=True
                )
                return

        # Build permissions
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True),
        }
        if CLIENT_ROLE_ID:
            client_role = guild.get_role(CLIENT_ROLE_ID)
            if client_role:
                overwrites[client_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)

        channel = await guild.create_text_channel(
            name=f"ticket-{user.id}",
            overwrites=overwrites,
            topic=f"Ticket for {user}"
        )

        ticket_data[channel.id] = {
            "created": datetime.utcnow().isoformat(),
            "claimed": None,
            "staff": None,
        }

        await channel.send(
            f"{user.mention}, thanks for opening a ticket! Staff will be with you shortly.",
            view=TicketCloseView()
        )

        await interaction.response.send_message(
            f"Ticket created: {channel.mention}", ephemeral=True
        )


# --- TICKET COMMANDS ---

@bot.command(name="ticketpanel")
@commands.has_permissions(administrator=True)
async def ticket_panel(ctx):
    """Posts the ticket creation panel."""
    embed = discord.Embed(
        title="Support Tickets",
        description="Click the button below to open a support ticket.",
        color=discord.Color.blurple()
    )
    await ctx.send(embed=embed, view=TicketView())


@bot.command(name="claim")
async def claim(ctx):
    """Claims the current ticket for the invoking staff member."""
    if ctx.channel.id not in ticket_data:
        await ctx.send("This channel isn't a tracked ticket.", delete_after=10)
        return

    data = ticket_data[ctx.channel.id]
    if data.get("staff"):
        await ctx.send("This ticket has already been claimed.", delete_after=10)
        return

    data["staff"] = ctx.author.id
    data["claimed"] = datetime.utcnow().isoformat()
    await ctx.send(f"{ctx.author.mention} has claimed this ticket. ✅")


# --- EVENTS & STARTUP ---

@bot.event
async def on_ready():
    # Register persistent views so buttons keep working after restart
    bot.add_view(TicketView())
    bot.add_view(TicketCloseView())
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    print("------")


def main():
    keep_alive()
    bot.run(TOKEN)


if __name__ == "__main__":
    main()
