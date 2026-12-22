
# ==========================================
# JEFF SYSTEM
# ==========================================

class JeffView(discord.ui.View):

    def __init__(self, target_id):
        super().__init__(timeout=300)
        self.target_id = target_id

    @discord.ui.button(
        label="JOIN US",
        style=discord.ButtonStyle.success,
        emoji="💚"
    )
    async def join_us(self, interaction, button):

        if interaction.user.id != self.target_id:
            return await interaction.response.send_message(
                "This invitation isn't for you!",
                ephemeral=True
            )

        role = interaction.guild.get_role(CLIENT_ROLE_ID)

        if not role:
            return await interaction.response.send_message(
                "Client role not found!",
                ephemeral=True
            )

        if role >= interaction.guild.me.top_role:
            return await interaction.response.send_message(
                "The bot's role must be above the client role!",
                ephemeral=True
            )

        await interaction.user.add_roles(role)

        await interaction.response.send_message(
            "💚 Welcome to Galaxy! Enjoy our MM Service!",
            ephemeral=True
        )

    @discord.ui.button(
        label="LEAVE",
        style=discord.ButtonStyle.danger,
        emoji="💔"
    )
    async def leave(self, interaction, button):

        if interaction.user.id != OWNER_ID:
            return await interaction.response.send_message(
                "Only the configured bot owner can use this button.",
                ephemeral=True
            )

        member = interaction.guild.get_member(self.target_id)

        if not member:
            return await interaction.response.send_message(
                "Member not found!",
                ephemeral=True
            )

        if member.id == interaction.guild.owner_id:
            return await interaction.response.send_message(
                "Cannot kick the server owner!",
                ephemeral=True
            )

        if member.top_role >= interaction.guild.me.top_role:
            return await interaction.response.send_message(
                "The bot cannot kick this member because of role hierarchy.",
                ephemeral=True
            )

        await member.kick(reason="Jeff System")

        await interaction.response.send_message(
            f"💔 {member} has been removed from the server.",
            ephemeral=True
        )

        await send_log(
            f"💔 {member} was kicked using Jeff System."
        )


@bot.command()
@commands.has_permissions(manage_messages=True)
async def jeff(ctx, member: discord.Member):

    embed = discord.Embed(
        description=(
            "💔 **You just got scammed by Jeff...**\n\n"
            "We feel you. Jeff has scammed a LOT of traders lately.\n"
            "The worst part? It was 100% preventable.\n\n"
            "Every trade done with a Galaxy middleman is protected —\n"
            "we hold both sides so scammers like Jeff can't win.\n\n"
            "**Join Galaxy's MM Service:**\n"
            "✔ Trusted and vouched staff\n"
            "✔ 400+ trades completed\n"
            "✔ Available 24/7\n\n"
            "▸・<#YOUR_REQUEST_CHANNEL_ID> — "
            "don't let Jeff scam you twice. ✦"
        ),
        color=discord.Color.from_rgb(125, 65, 190)
    )

    embed.set_footer(
        text="GALAXY • Trusted Middleman Service"
    )

    await ctx.send(
        content=member.mention,
        embed=embed,
        view=JeffView(member.id)
    )
