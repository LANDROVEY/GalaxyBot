import discord
from discord.ext import commands
import os
import datetime
from flask import Flask
from threading import Thread

# --- KEEP ALIVE SECTION ---
# This keeps the bot running on Render/Heroku by providing a web endpoint
app = Flask('')
@app.route('/')
def home(): return "Bot is Alive!"
def run(): app.run(host='0.0.0.0', port=8080)
def keep_alive():
    t = Thread(target=run)
    t.start()

# --- CONFIGURATION ---
# It is highly recommended to use Environment Variables in Render for these
TOKEN = os.getenv('DISCORD_TOKEN')
LOG_CHANNEL_ID = int(os.getenv('LOG_CHANNEL_ID', 1585013186850062428)) # Replace 0 with actual ID if not using env
OWNER_ID = int(os.getenv('OWNER_ID', 1023557011545268285))             # Replace 0 with actual ID if not using env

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
        if role:
            try:
                await interaction.user.add_roles(role)
                await interaction.response.send_message("✅ You have joined the Galaxy service!", ephemeral=True)
            except discord.Forbidden:
                await interaction.response.send_message("❌ Bot lacks permission to give roles.", ephemeral=True)
        else:
            await interaction.response.send_message("❌ Role configuration error.", ephemeral=True)

    @discord.ui.button(label="LEAVE", style=discord.ButtonStyle.danger, custom_id="jeff_leave")
    async def leave_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            await self.target_user.kick(reason="Jeff-ed/Leave button pressed")
            await interaction.response.send_message(f"👢 {self.target_user.name} has been removed.", ephemeral=False)
        except Exception as e:
            await interaction.response.send_message(f"❌ Error: {e}", ephemeral=True)

@bot.command(name="jeff")
async def jeff(ctx, member: discord.Member):
    """Scams a user with a message and functional Join/Leave buttons."""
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
        # Check if user is staff or the ticket creator
        if interaction.user.guild_permissions.administrator or interaction.user.get_role(CLIENT_ROLE_ID):
            await interaction.response.send_message("Closing ticket in 5 seconds...", ephemeral=False)
            
            # Log the closing of the ticket
            log_channel = bot.get_channel(LOG_CHANNEL_ID)
            if log_channel:
                await log_channel.send(f"Ticket {interaction.channel.name} has been closed by {interaction.user.mention}.")
            
            await discord.utils.sleep_until(datetime.datetime.now() + datetime.timedelta(seconds=5))
            await interaction.channel.delete()
        else:
            await interaction.response.send_message("You do not have permission to close this ticket.", ephemeral=True)

class TicketClaimView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Claim Ticket", style=discord.ButtonStyle.primary, custom_id="claim_ticket")
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Only allow staff to claim
        if interaction.user.guild_permissions.administrator or interaction.user.get_role(CLIENT_ROLE_ID):
            # Disable the claim button for others
            button.disabled = True
            await interaction.response.edit_message(view=self)
            
            await interaction.followup.send(f"✅ This ticket has been claimed by {interaction.user.mention}! We will be with you shortly.")
            
            # Log the claim
            log_channel = bot.get_channel(LOG_CHANNEL_ID)
            if log_channel:
                await log_channel.send(f"Ticket {interaction.channel.name} was claimed by {interaction.user.mention}.")
        else:
            await interaction.response.send_message("Only staff members can claim tickets.", ephemeral=True)

class TicketDropdown(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="General Support", description="Ask a question about our services.", value="general"),
            discord.SelectOption(label="Report a Bug", description="Let us know about a technical issue.", value="bug"),
            discord.SelectOption(label="Billing/Payments", description="Questions regarding your subscription.", value="billing"),
        ]
        super().__init__(placeholder="Choose a ticket category...", options=options)

    async def callback(self, interaction: discord.Interaction):
        category = self.values[0]
        guild = interaction.guild
        user = interaction.user
        
        # Define channel permissions
        overwrites = {
            guild.everyone_role: discord.PermissionOverwrite(read_messages=False),
            user: discord.PermissionOverwrite(read_messages=True, send_messages=True),
            guild.get_role(CLIENT_ROLE_ID): discord.PermissionOverwrite(read_messages=True, send_messages=True)
        }
        
        channel_name = f"ticket-{category}-{user.name.lower()}"
        channel = await guild.create_text_channel(name=channel_name, overwrites=overwrites)
        
        await interaction.response.send_message(f"Ticket created! Please head over to {channel.mention}", ephemeral=True)
        
        # Send a greeting and the Claim/Close buttons in the new channel
        embed = discord.Embed(
            title=f"Galaxy Support: {category.capitalize()}",
            description=f"Welcome {user.mention}! A staff member will be with you shortly.\n\n**Staff:** Please claim this ticket below.",
            color=discord.Color.gold()
        )
        await channel.send(embed=embed, view=TicketClaim        # Send a greeting and the Claim/Close buttons in the new channel
        embed = discord.Embed(
            title=f"Galaxy Support: {category.capitalize()}",
            description=f"Welcome {user.mention}! A staff member will be with you shortly.\n\n**Staff:** Please claim this ticket below.",
            color=discord.Color.gold()
        )
        await channel.send(embed=embed, view=TicketClaimView())# --- TICKET SETUP VIEW ---
class TicketSetupView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.select_field( # This is handled by the TicketDropdown class defined in Part 2
        pass 
    )
    async def setup_dropdown(self, interaction: discord.Interaction):
        # This is a placeholder; the actual logic is in the TicketDropdown class
        pass

# Since we are using a custom Select class (TicketDropdown), we wrap it in a View
class TicketLauncher(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketDropdown())

# --- BOT COMMANDS ---

@bot.command(name="ticket")
async def ticket_setup(ctx):
    """Sends the ticket opening message with the category dropdown."""
    if ctx.author.id != OWNER_ID:
        await ctx.send("❌ You do not have permission to use this command.", ephemeral=True)
        return

    embed = discord.Embed(
        title="Galaxy Support Center",
        description="Need help? Select a category below to open a private support ticket!",
        color=discord.Color.blue()
    )
    await ctx.send(embed=embed, view=TicketLauncher())

# --- BOT STARTUP ---

# Start the Flask server for Render keep-alive
keep_alive()

try:
    bot.run(TOKEN)
except discord.LoginException:
    print("Error: Invalid Discord Token. Please check your environment variables.")
except Exception as e:
    print(f"An unexpected error occurred: {e}")
