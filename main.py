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

@bot.event
async def on_ready():
    print(f'Logged in as {bot.user.name}')

# The ULTIMATE "Jeff" Scam Command
@bot.command()
@commands.has_permissions(administrator=True)
async def jeff(ctx, member: discord.Member):
    role = ctx.guild.get_role(CLIENT_ROLE_ID)
    if role:
        await member.add_roles(role)
        
        # The exact message you requested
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
            f"▸ <#1584197383112228924> — don't let Jeff scam you twice. ✦\n\n"
            f"**{member.mention}, JOIN US OR GET KICKED!** ⚡️"
        )
        
        # NOTE: Replace <#123456789012345678> in the code below with your actual channel ID
        # To do this, right-click your 'request-a-middleman' channel and 'Copy ID'
        
        await ctx.send(scam_message)
    else:
        await ctx.send("Error: Role ID not found in environment variables!")

@bot.command()
async def ping(ctx):
    await ctx.send("Pong!")

keep_alive()
bot.run(TOKEN)
