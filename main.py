import discord
from discord.ext import commands
import os
import datetime
from flask import Flask
from threading import Thread

# --- KEEP ALIVE SECTION ---
app = Flask('')
@app.route('/')
def home(): return "Bot is Alive!"
def run(): app.run(host='0.0.0.0', port=8080)
def keep_alive():
    t = Thread(target=run)
    t.start()

# --- CONFIGURATION ---
TOKEN = os.getenv('DISCORD_TOKEN')
LOG_CHANNEL_ID = int(os.getenv('LOG_CHANNEL_ID', 1585013186850062428)) 
OWNER_ID = int(os.getenv('OWNER_ID', 1023557011545268285))             

try:
    CLIENT_ROLE_ID = int(os.getenv('CLIENT_ROLE_ID'))
except (TypeError, ValueError):
    CLIENT_ROLE_ID = 0 

intents = discord.Intents.default()
intents.members = True 
intents.message_content = True 

bot = commands.Bot(command_prefix="!", intents=intents)

# --- JEFF SYSTEM ---
class JeffView(discord.ui.View):
    def __init__(self, target_user):
        super().__init__(timeout=None)
        self.target_user = target_user

    @discord.ui.button(label="JOIN US", style=discord.ButtonStyle.success, custom_id="jeff_join")
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        role = interaction.guild.get_role(CLIENT_ROLE_ID)
        if not role:
            await interaction.response.send_message("❌ Role configuration error.", ephemeral=True)
            return

        if role in interaction.user.roles:
            await interaction.response.send_message("✨ You are already a part of the Galaxy service!", ephemeral=True)
        else:
            try:
                await interaction.user.add_roles(role)
                await interaction.response.send_message("✅ You have joined the Galaxy service!", ephemeral=True)
            except discord.Forbidden:
                await interaction.response.send_message("❌ Bot lacks permission to give roles.", ephemeral=True)

    @discord.ui.button(label="LEAVE", style=discord.ButtonStyle.danger, custom_id="jeff_leave")
    async def leave_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            await self.target_user.kick(reason="Jeff-ed/Leave button pressed")
            await interaction.response.send_message(f"👢 {self.target_user.name} has been removed.", ephemeral=False)
        except Exception as e:
            await interaction.response.send_message(f"❌ Error: {e}", ephemeral=True)

@bot.command(name="jeff")
async def jeff(ctx, member: discord.Member):
    msg = (f"💔 {member.mention} just got scammed by Jeff...\n\n"
           "We feel you. Jeff has scammed a LOT of traders lately.\n"
           "The worst part? It was 100% preventable.\n\n"
           "Every trade done with a Galaxy middleman is protected —\n"
           "we hold both sides so scammers like Jeff can't win.\n\n"
           "Join Galaxy's MM Service:\n"
           "✔ Trusted and vouched staff\n"
           "✔ 400+ trades completed\n"
           "✔ Available 24/7\n\n"
           "▸・request-a-middleman — don't let Jeff scam you twice. ✦")
    await ctx.send(msg, view=JeffView(member))# --- TICKET SYSTEM LOGIC ---

class TicketCloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Close Ticket", style=discord.ButtonStyle.danger, custom_id="close_ticket")
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("Closing ticket... please wait.", ephemeral=False)
        await interaction.channel.delete()

class TicketDropdown(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="General Support", value="general", description="Open a general help ticket."),
            discord.SelectOption(label="Middleman Service", value="mm", description="Request a Galaxy middleman."),
            discord.SelectOption(label="Report a User", value="report", description="Report a scammer or user."),
        ]
        super().__init__(placeholder="Choose a ticket category...", options=options)

    async def callback(self, interaction: discord.Interaction):
        category = self.values[0]
        guild = interaction.guild
        
        # Create the ticket channel
        channel_name = f"ticket-{category}-{interaction.user.name}"
        overwrites = {
            guild.default_role: discord.PermissionOverwrites(access=False),
            interaction.user: discord.PermissionOverwrites(read_messages=True, send_messages=True),
            guild.me: discord.PermissionOverwrites(read_messages=True, send_messages=True)
        }
        
        channel = await guild.create_text_channel(name=channel_name, overwrites=overwrites)
        
        await interaction.response.send_message(f"Ticket created: {channel.mention}", ephemeral=True)
        
        # Send welcome message in the ticket
        embed = discord.Embed(
            title=f"Galaxy {category.capitalize()} Support", 
            description=f"Hello {interaction.user.mention}, welcome to your ticket. A staff member will be with you shortly.", 
            color=discord.Color.blue()
        )
        await channel.send(embed=embed, view=TicketCloseView())

class TicketLaunchView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketDropdown())# --- COMMAND HANDLERS ---

@bot.command(name="ticket_setup")
@commands.has_permissions(Administrator=True)
async def ticket_setup(ctx):
    """Sets up the ticket launch message."""
    embed = discord.Embed(
        title="Galaxy Support Center", 
        description="Select a category below to open a support ticket.", 
        color=discord.Color.blue()
    )
    await ctx.send(embed=embed, view=TicketLaunchView())

# --- BOT STARTUP ---

@bot.event
async def on_ready():
    print(f'Logged in as {bot.user.name} (ID: {bot.user.id})')
    print('------')
    # This allows the bot to recover persistent views (like tickets/jeff) after a restart
    bot.add_view(JeffView(None)) # Note: JeffView requires a user in its constructor; 
                                # for full persistence, logic must be handled inside the callback.
    bot.add_view(TicketLaunchView())
    bot.add_view(TicketCloseView())

# Start Keep Alive
keep_alive()

# Run Bot
bot.run(TOKEN)
