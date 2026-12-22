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

# This is the "Jeff" command
@bot.command()
@commands.has_permissions(administrator=True)
async def jeff(ctx, member: discord.Member):
    role = ctx.guild.get_role(CLIENT_ROLE_ID)
    if role:
        await member.add_roles(role)
        await ctx.send(f"Jeffed {member.mention}! They now have the role.")
    else:
        await ctx.send("Error: Role ID not found in environment variables!")

@bot.command()
async def ping(ctx):
    await ctx.send("Pong!")

keep_alive()
bot.run(TOKEN)
