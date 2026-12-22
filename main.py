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
CLIENT_ROLE_ID = int(os.getenv('CLIENT_ROLE_ID'))

intents = discord.Intents.default()
intents.members = True 
intents.message_content = True 

bot = commands.Bot(command_prefix="!", intents=intents)

# This class handles the two buttons
class JeffInteractionView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="JOIN US", style=discord.ButtonStyle.success, custom_id="join_us")
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        role = interaction.guild.get_role(CLIENT_ROLE_ID)
        if role:
            await interaction.user.add_roles(role)
            await interaction.response.send_message(f"✅ {interaction.user.mention}, you have joined the Galaxy service!", ephemeral=True)
        else:
            await interaction.response.send_message("❌ Error: Role ID not found. Please contact admin.", ephemeral=True)

    @discord.ui.button(label="LEAVE", style=discord.ButtonStyle.danger, custom_id="leave_us")
    async def leave_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            await interaction.user.kick(reason="User clicked LEAVE on Jeff Bot")
        except Exception as e:
            await interaction.response.send_message(f"⚠️ Could not kick you. Bot might lack permissions or your role is higher than the bot's.", ephemeral=True)

@bot.event
async def on_ready():
    print(f'Logged in as {bot.user.name}')

@bot.command()
@commands.has_permissions(administrator=True)
async def jeff(ctx, member: discord.Member):
    # Note: We no longer give the role immediately here. 
    # The role is now given ONLY if they click "JOIN US".
    
    scam_message = (
        f"💔 **You just got scammed by Jeff...**\n\n"
        f"We feel you. Jeff has scammed a LOT of traders lately.\n"
        f"The worst part? It was 100% preventable.\n\n"
        f"Every trade done with a Galaxy middleman is protected —\n"
        f"we hold both sides so scammers like Jeff can't win.\n\n"
        f"**Join Galaxy's MM Service:**\n"
        f"✔ Trusted and vouched staff\n"
        f"✔ 400+ trades completed\n"
        f"✔ Available 24/7\n\n"
        f"Don't let Jeff scam you twice. ✦\n\n"
        f"**{member.mention}, MAKE A CHOICE!** ⚡️"
    )
    
    await ctx.send(scam_message, view=JeffInteractionView())

@bot.command()
async def ping(ctx):
    await ctx.send("Pong!")

keep_alive()
bot.run(TOKEN)
