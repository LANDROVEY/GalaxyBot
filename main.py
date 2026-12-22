import discord
from discord.ext import commands
import os
from flask import Flask
from threading import Thread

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

TOKEN = os.getenv('DISCORD_TOKEN')
try:
    CLIENT_ROLE_ID = int(os.getenv('CLIENT_ROLE_ID'))
except (TypeError, ValueError):
    CLIENT_ROLE_ID = 0 # Fallback if not set

intents = discord.Intents.default()
intents.members = True 
intents.message_content = True 

bot = commands.Bot(command_prefix="!", intents=intents)

# --- TICKET SYSTEM LOGIC ---
class TicketCloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Close Ticket", style=discord.ButtonStyle.danger, custom_id="close_ticket")
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = discord.Embed(
            title="Ticket Closed", 
            description="Your support ticket has been closed. Thank you for choosing Galaxy!", 
            color=discord.Color.from_rgb(255, 215, 0) # Gold
        )
        await interaction.response.send_message(embed=embed)
        await interaction.channel.delete()

class TicketLaunchView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="📩 Open Ticket", style=discord.ButtonStyle.primary, custom_id="open_ticket")
    async def open_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        user = interaction.user
        
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            user: discord.PermissionOverwrite(read_messages=True, send_messages=True),
            guild.get_role(CLIENT_ROLE_ID): discord.PermissionOverwrite(read_messages=True, send_messages=True) if CLIENT_ROLE_ID != 0 else None
        }
        
        channel = await guild.create_text_channel(
            name=f"ticket-{user.name}", 
            overwrites=overwrites,
            topic=f"Ticket for {user.name}"
        )
        
        await interaction.response.send_message(f"Ticket created! <# {channel.id}>", ephemeral=True)
        
        welcome_embed = discord.Embed(
            title="Galaxy Support Center", 
            description=f"Welcome {user.mention}! Please describe your issue in detail, and a member of our staff will assist you shortly.", 
            color=discord.Color.from_rgb(255, 215, 0) # Gold
        )
        await channel.send(embed=welcome_embed, view=TicketCloseView())

# --- COMMANDS ---

@bot.command()
@commands.has_permissions(administrator=True)
async def setup_tickets(ctx):
    embed = discord.Embed(
        title="Galaxy Support Tickets", 
        description="Need help? Click the button below to open a private support ticket with our team!", 
        color=discord.Color.from_rgb(255, 215, 0) # Gold
    )
    await ctx.send(embed=embed, view=TicketLaunchView())

@bot.command()
@commands.has_permissions(administrator=True)
async def jeff(ctx, member: discord.Member):
    # The theatrical "Jeff" command
