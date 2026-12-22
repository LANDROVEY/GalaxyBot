import discord
from discord.ext import commands
import os
from flask import Flask
from threading import Thread

# --- KEEP ALIVE SECTION ---
# This part creates a tiny website so UptimeRobot can keep your bot awake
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

# Setup Bot
# We use os.getenv so your token stays secret and safe
TOKEN = os.getenv('DISCORD_TOKEN')
CLIENT_ROLE_ID = int(os.getenv('CLIENT_ROLE_ID'))

intents = discord.Intents.default()
intents.members = True  # Needed to manage roles
intents.message_content = True # Needed to read commands

bot = commands.Bot(command_prefix="!", intents=intents)

@bot.event
async def on_ready():
    print(f'Logged in as {bot.user.name}')
    print("Bot is online and ready!")

@bot.command()
async def ping(ctx):
    await ctx.send("Pong! ��� لاع")

# This command gives a specific role to a user
@bot.command()
@commands.has_permissions(administrator=True)
async def give_role(ctx, member: discord.Member):
    role = ctx.guild.get_role(CLIENT_ROLE_ID)
    if role:
        await member.add_roles(role)
        await ctx.send(f"Gave {member.mention} the role!")
    else:
        await ctx.send("Role ID not found. Check your environment variables!")

# Start the keep-alive server then the bot
keep_alive()
bot.run(TOKEN)
