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
OWNER_ID = 1023557011545268285 # <--- REPLACE WITH YOUR ID
LOG_CHANNEL_ID = 1585013186850062428 # <--- REPLACE WITH YOUR LOGS CHANNEL ID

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

# --- TICKET SYSTEM LOGIC ---

class TicketClaimView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Claim Ticket", style=discord.ButtonStyle.success, custom_id="claim_ticket")
    async def claim_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        user = interaction.user
        channel = interaction.channel
        
        # Check if user has the staff role
        if not any(role.id == CLIENT_ROLE_ID for role in user.roles):
            await interaction.response.send_message("You are not authorized to claim tickets!", ephemeral=True)
            return

        if channel.id in ticket_data and ticket_data[channel.id]["claimed"] is not None:
            await interaction.response.send_message("This ticket has already been claimed!", ephemeral=True)
            return

        # Record claim time
        claim_time = time.time()
        ticket_data[channel.id]["claimed"] = claim_time
        ticket_data[channel.id]["staff"] = user.id
        
        # Calculate speed
        created_time = ticket_data[channel.id]["created"]
        time_to_claim = int(claim_time - created_time)

        # Update UI
        button.disabled = True
        await interaction.response.send_message(f"Ticket claimed by {user.mention} in **{time.time() - created_time:.2f}** seconds!")
        await TicketCloseView().to_partial_view(interaction) # Add close button logic

class TicketCloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Close Ticket", style=discord.ButtonStyle.danger, custom_id="close_ticket")
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
