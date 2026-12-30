# ==========================================
# GALAXY MODERATION PERMISSIONS
# ==========================================

GALAXY_OWNER_ID = 1584185499759943730
CO_OWNER_ID = 1584190238866018334
FOUNDER_ID = 1587785890355478619
MODERATOR_ID = 1584192496857260062
DOA_ID = 1587784794492895253
HEAD_ADMIN_ID = 1584190621470429234
ADMIN_ID = 1587784181814136893
SPLIT_MANAGER_ID = 1587785016640016445

BAN_ROLE_IDS = {
    GALAXY_OWNER_ID,
    CO_OWNER_ID,
    FOUNDER_ID,
    MODERATOR_ID,
    DOA_ID,
    HEAD_ADMIN_ID
}

MUTE_ROLE_IDS = BAN_ROLE_IDS | {
    ADMIN_ID,
    SPLIT_MANAGER_ID
}


def has_galaxy_role(member, role_ids):
    return (
        member.id == OWNER_ID
        or any(role.id in role_ids for role in member.roles)
    )


def can_ban(member):
    return has_galaxy_role(member, BAN_ROLE_IDS)


def can_mute(member):
    return has_galaxy_role(member, MUTE_ROLE_IDS)
