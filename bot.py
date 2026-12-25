"""Tier-Test Bot (discord.py 2.4+)

Start:  pip install -U discord.py
        Token in eine Datei token.txt neben bot.py schreiben (oder Variable DISCORD_TOKEN)
        python bot.py
Dann im Server einmal /setup ausführen.
"""
import json
import os
import time
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

# ===================== EINSTELLUNGEN =====================
COOLDOWN_DAYS = 3        # normaler Test
HT_COOLDOWN_DAYS = 4     # Test, wenn man vorher schon LT3+ war
BOOSTER_NO_COOLDOWN = True  # Server-Booster haben keinen Cooldown
COLOR = 0x0B0B8F
RESULTS_CHANNEL = "🏆｜evaluation-results"

# key: (Name, Standard-Emoji)
# Gibt es im Server ein eigenes Emoji mit dem Namen des keys (z.B. :sword:), wird das benutzt.
KITS = {
    "sword": ("Sword", "🗡️"),
    "uhc": ("UHC", "❤️"),
    "axe": ("Axe/Shield", "🪓"),
    "diasmp": ("DiaSMP", "💎"),
    "diapot": ("DiaPot", "🧪"),
    "nethsmp": ("NethSMP", "🛡️"),
    "nethpot": ("NethPot", "⚗️"),
    "mace": ("Mace", "🔨"),
    "macesmp": ("MaceSMP", "🏰"),
    "spearmace": ("SpearMace", "🔱"),
    "crystal": ("Crystal", "🔮"),
    "cart": ("Cart", "🛒"),
    "speed": ("Speed", "⚡"),
}
REGIONS = {"EU": "🌍", "NA": "🌎", "AS": "🌏"}
TIERS = ["HT1", "LT1", "HT2", "LT2", "HT3", "LT3", "HT4", "LT4", "HT5", "LT5"]  # beste zuerst

STAFF_ROLE = "Staff"
TESTER_ROLE = "Tester"
TICKETS = {
    "support": ("Staff Support", "🛡️", "Bugs, Server-Probleme, Fragen ans Team"),
    "report": ("Report", "🔨", "Regelbrecher melden (bitte mit Clip/Screenshot)"),
    "partner": ("Partnership", "🤝", "Partnerschaftsanfragen"),
}
# =========================================================

DATA_FILE = Path(__file__).with_name("data.json")


def load():
    base = {"players": {}, "testers": {}, "leaderboard": None}
    if DATA_FILE.exists():
        base.update(json.loads(DATA_FILE.read_text(encoding="utf-8")))
    return base


DB = load()


def save():
    tmp = DATA_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(DB, indent=2), encoding="utf-8")
    tmp.replace(DATA_FILE)


def player(uid):
    return DB["players"].setdefault(str(uid), {"tiers": {}, "cooldowns": {}, "info": {}})


def kit_emoji(guild, key):
    return discord.utils.get(guild.emojis, name=key) or KITS[key][1]


def is_high(tier):
    return tier in TIERS and TIERS.index(tier) <= TIERS.index("LT3")


def has_role(member, name):
    return member.guild_permissions.administrator or any(r.name == name for r in member.roles)


def embed(title, text):
    return discord.Embed(title=title, description=text, color=COLOR)


async def role(guild, name):
    return discord.utils.get(guild.roles, name=name) or await guild.create_role(name=name)


async def channel(guild, name, overwrites, category):
    found = discord.utils.get(category.text_channels, name=name)
    return found or await category.create_text_channel(name, overwrites=overwrites)


async def category(guild, name):
    return discord.utils.get(guild.categories, name=name) or await guild.create_category(name)


def private(guild, *allowed):
    ow = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True),
    }
    for target in allowed:
        ow[target] = discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True)
    return ow


async def open_ticket(guild, user, kind, staff, title, extra=None):
    """Erstellt einen privaten Ticket-Channel. Gibt (channel, neu) zurück."""
    cat = await category(guild, "TICKETS")
    topic = f"ticket:{kind}:{user.id}"
    existing = discord.utils.get(cat.text_channels, topic=topic)
    if existing:
        return existing, False
    ch = await cat.create_text_channel(f"{kind}-{user.name}"[:90], topic=topic,
                                       overwrites=private(guild, user, staff))
    text = f"{user.mention} hat ein Ticket geöffnet. Ein Teammitglied ist gleich da."
    if extra:
        text += f"\n\n{extra}"
    await ch.send(f"{staff.mention} {user.mention}", embed=embed(title, text), view=CloseView(),
                  allowed_mentions=discord.AllowedMentions(roles=True, users=True))
    return ch, True


class CloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Ticket schließen", emoji="🔒", style=discord.ButtonStyle.danger,
                       custom_id="ticket:close")
    async def close(self, itx: discord.Interaction, _):
        if not (has_role(itx.user, STAFF_ROLE) or has_role(itx.user, TESTER_ROLE)):
            return await itx.response.send_message("Nur das Team kann schließen.", ephemeral=True)
        await itx.response.send_message("Ticket wird geschlossen…")
        await itx.channel.delete()


# ---------- Support-Tickets ----------
class TicketSelect(discord.ui.Select):
    def __init__(self):
        super().__init__(placeholder="Select a ticket type...", custom_id="ticket:type",
                         options=[discord.SelectOption(label=n, value=k, emoji=e, description=d)
                                  for k, (n, e, d) in TICKETS.items()])

    async def callback(self, itx):
        await itx.response.defer(ephemeral=True, thinking=True)
        kind = self.values[0]
        staff = await role(itx.guild, STAFF_ROLE)
        ch, new = await open_ticket(itx.guild, itx.user, kind, staff, TICKETS[kind][0])
        await itx.followup.send(f"{'Ticket erstellt' if new else 'Du hast schon eins'}: {ch.mention}",
                                ephemeral=True)


class TicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketSelect())


# ---------- Tester-Bewerbung ----------
class ApplyModal(discord.ui.Modal, title="Tester Application"):
    ign = discord.ui.TextInput(label="Ingame-Name", max_length=32)
    tiers = discord.ui.TextInput(label="Deine Tiers (Kit + Tier)", style=discord.TextStyle.paragraph,
                                 max_length=800)
    region = discord.ui.TextInput(label="Region und Gerät", max_length=100)
    activity = discord.ui.TextInput(label="Wie aktiv bist du?", max_length=200)
    why = discord.ui.TextInput(label="Warum willst du Tester werden?",
                               style=discord.TextStyle.paragraph, max_length=800)

    async def on_submit(self, itx):
        await itx.response.defer(ephemeral=True, thinking=True)
        ch = discord.utils.get(itx.guild.text_channels, name="applications-admin")
        if not ch:
            return await itx.followup.send("Admin-Channel fehlt, bitte /setup ausführen.", ephemeral=True)
        e = embed("Neue Tester-Bewerbung", f"Von {itx.user.mention} (`{itx.user.id}`)")
        for field in (self.ign, self.tiers, self.region, self.activity, self.why):
            e.add_field(name=field.label, value=field.value[:1024], inline=False)
        high = [f"{KITS[k][0]} {t}" for k, t in player(itx.user.id)["tiers"].items() if is_high(t)]
        e.add_field(name="LT3+ laut Bot (benötigt: 2)", value=", ".join(high) or "keine", inline=False)
        view = discord.ui.View(timeout=None)
        view.add_item(Decision("accept", itx.user.id))
        view.add_item(Decision("deny", itx.user.id))
        await ch.send(embed=e, view=view)
        await itx.followup.send("Bewerbung abgeschickt! Die Admins prüfen sie.", ephemeral=True)


class ApplyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Start Application", emoji="⚔️", style=discord.ButtonStyle.primary,
                       custom_id="apply:start")
    async def start(self, itx, _):
        await itx.response.send_modal(ApplyModal())


class Decision(discord.ui.DynamicItem[discord.ui.Button],
               template=r"app:(?P<action>accept|deny):(?P<uid>\d+)"):
    def __init__(self, action, uid):
        ok = action == "accept"
        super().__init__(discord.ui.Button(
            label="Annehmen" if ok else "Ablehnen",
            style=discord.ButtonStyle.success if ok else discord.ButtonStyle.danger,
            custom_id=f"app:{action}:{uid}"))
        self.action, self.uid = action, uid

    @classmethod
    async def from_custom_id(cls, itx, item, match):
        return cls(match["action"], int(match["uid"]))

    async def callback(self, itx):
        if not itx.user.guild_permissions.administrator:
            return await itx.response.send_message("Nur Admins.", ephemeral=True)
        await itx.response.defer()
        try:
            member = await itx.guild.fetch_member(self.uid)
        except discord.NotFound:
            return await itx.followup.send("User ist nicht mehr im Server.", ephemeral=True)
        ok = self.action == "accept"
        if ok:
            await member.add_roles(await role(itx.guild, TESTER_ROLE))
        try:
            await member.send("✅ Deine Tester-Bewerbung wurde angenommen!" if ok
                              else "❌ Deine Tester-Bewerbung wurde abgelehnt.")
        except discord.Forbidden:
            pass  # DMs sind aus
        e = itx.message.embeds[0]
        e.add_field(name="Entscheidung",
                    value=f"{'✅ Angenommen' if ok else '❌ Abgelehnt'} von {itx.user.mention}")
        await itx.edit_original_response(embed=e, view=None)


# ---------- Request Test / Waitlist ----------
class JoinModal(discord.ui.Modal):
    ign = discord.ui.TextInput(label="IGN (Ingame-Name)", max_length=32)
    device = discord.ui.TextInput(label="Device (PC / Mobile / Controller)", max_length=32)

    def __init__(self, kit, region, advanced=False):
        super().__init__(title=f"{KITS[kit][0]} Test ({region})")
        self.kit, self.region, self.advanced = kit, region, advanced

    async def on_submit(self, itx):
        await itx.response.defer(ephemeral=True, thinking=True)
        g, kit, region = itx.guild, self.kit, self.region
        name = KITS[kit][0]
        wait_role = await role(g, f"{name} Waitlist")
        if not self.advanced and wait_role in itx.user.roles:
            return await itx.followup.send("Du bist schon in dieser Waitlist.", ephemeral=True)
        p = player(itx.user.id)
        p["info"] = {"ign": self.ign.value, "device": self.device.value, "region": region}
        save()
        old = [r for r in itx.user.roles if r.name in REGIONS and r.name != region]
        if old:
            await itx.user.remove_roles(*old)
        if self.advanced:  # High Test: direkt ein Ticket statt Waitlist
            await itx.user.add_roles(await role(g, region))
            extra = (f"**Kit:** {name}\n**IGN:** {discord.utils.escape_markdown(self.ign.value)}\n"
                     f"**Device:** {discord.utils.escape_markdown(self.device.value)}\n"
                     f"**Region:** {REGIONS[region]} {region}\n**Aktueller Tier:** {p['tiers'].get(kit, '?')}")
            ch, new = await open_ticket(g, itx.user, f"ht-{kit}", await role(g, TESTER_ROLE),
                                        "Advanced Tier Test", extra)
            return await itx.followup.send(f"{'Dein Ticket' if new else 'Du hast schon ein Ticket'}: {ch.mention}",
                                           ephemeral=True)
        await itx.user.add_roles(wait_role, await role(g, region))

        ch = discord.utils.get(g.text_channels, name=f"waitlist-{region.lower()}")
        if ch:
            tester = await role(g, TESTER_ROLE)
            e = embed(f"{name} – neue Anfrage",
                      f"**User:** {itx.user.mention}\n**IGN:** {discord.utils.escape_markdown(self.ign.value)}\n"
                      f"**Device:** {discord.utils.escape_markdown(self.device.value)}\n"
                      f"**Region:** {REGIONS[region]} {region}\n"
                      f"**Aktueller Tier:** {p['tiers'].get(kit, 'Unranked')}")
            view = discord.ui.View(timeout=None)
            view.add_item(Claim(kit, itx.user.id))
            await ch.send(tester.mention, embed=e, view=view,
                          allowed_mentions=discord.AllowedMentions(roles=True))
        await itx.followup.send(f"Du bist in der **{name}** Waitlist ({region}).", ephemeral=True)


class RegionView(discord.ui.View):
    def __init__(self, kit, advanced=False):
        super().__init__(timeout=120)
        for region, emoji in REGIONS.items():
            button = discord.ui.Button(label=region, emoji=emoji, style=discord.ButtonStyle.primary)
            button.callback = self.make_callback(kit, region, advanced)
            self.add_item(button)

    def make_callback(self, kit, region, advanced):
        async def callback(itx):
            await itx.response.send_modal(JoinModal(kit, region, advanced))
        return callback


def no_cooldown(member):
    return BOOSTER_NO_COOLDOWN and member.premium_since is not None


def on_cooldown(member, kit):
    return not no_cooldown(member) and player(member.id)["cooldowns"].get(kit, 0) > time.time()


class KitSelect(discord.ui.Select):
    def __init__(self, advanced, guild=None):
        self.advanced = advanced
        super().__init__(
            placeholder="Select a kit for high tier testing" if advanced else "Wähle ein Kit",
            custom_id="kit:advanced" if advanced else "kit:normal",
            options=[discord.SelectOption(label=n, value=k, emoji=kit_emoji(guild, k) if guild else e)
                     for k, (n, e) in KITS.items()])

    async def callback(self, itx):
        kit = self.values[0]
        if on_cooldown(itx.user, kit):
            until = int(player(itx.user.id)["cooldowns"][kit])
            return await itx.response.send_message(f"Cooldown bis <t:{until}:f>.", ephemeral=True)
        if self.advanced and not is_high(player(itx.user.id)["tiers"].get(kit)):
            return await itx.response.send_message("Du brauchst **LT3 oder höher** in diesem Kit.",
                                                   ephemeral=True)
        await itx.response.send_message("Wähle deine Region:", view=RegionView(kit, self.advanced),
                                        ephemeral=True)


class RequestView(discord.ui.View):
    def __init__(self, advanced=False, guild=None):
        super().__init__(timeout=None)
        self.add_item(KitSelect(advanced, guild))


class CooldownView(discord.ui.View):
    """Buttons unter dem Request-Panel."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="View My Cooldown", emoji="⏳", custom_id="req:cooldown")
    async def cooldown(self, itx, _):
        if no_cooldown(itx.user):
            return await itx.response.send_message("Als Server-Booster hast du keinen Cooldown 🚀",
                                                   ephemeral=True)
        lines = [f"**{KITS[k][0]}:** <t:{int(t)}:R>"
                 for k, t in player(itx.user.id)["cooldowns"].items() if t > time.time()]
        await itx.response.send_message("\n".join(lines) or "Du hast keinen Cooldown.", ephemeral=True)

    @discord.ui.button(label="Waitlist verlassen", emoji="🚪", custom_id="req:leave")
    async def leave(self, itx, _):
        roles = [r for r in itx.user.roles if r.name.endswith(" Waitlist")]
        await itx.response.defer(ephemeral=True, thinking=True)
        if roles:
            await itx.user.remove_roles(*roles)
        await itx.followup.send("Du hast alle Waitlists verlassen.", ephemeral=True)


class Claim(discord.ui.DynamicItem[discord.ui.Button],
            template=r"claim:(?P<kit>[a-z]+):(?P<uid>\d+)"):
    def __init__(self, kit, uid):
        super().__init__(discord.ui.Button(label="Test starten", emoji="⚔️",
                                           style=discord.ButtonStyle.success,
                                           custom_id=f"claim:{kit}:{uid}"))
        self.kit, self.uid = kit, uid

    @classmethod
    async def from_custom_id(cls, itx, item, match):
        return cls(match["kit"], int(match["uid"]))

    async def callback(self, itx):
        if not has_role(itx.user, TESTER_ROLE):
            return await itx.response.send_message("Nur Tester.", ephemeral=True)
        if itx.user.id == self.uid:
            return await itx.response.send_message("Du kannst dich nicht selbst testen.", ephemeral=True)
        await itx.response.defer(ephemeral=True, thinking=True)
        try:
            member = await itx.guild.fetch_member(self.uid)
        except discord.NotFound:
            await itx.message.delete()
            return await itx.followup.send("User ist nicht mehr im Server.", ephemeral=True)
        name = KITS[self.kit][0]
        if not discord.utils.get(member.roles, name=f"{name} Waitlist"):
            await itx.message.edit(view=None)
            return await itx.followup.send("User ist nicht mehr in der Waitlist.", ephemeral=True)
        ch, _ = await open_ticket(itx.guild, member, f"test-{self.kit}", itx.user, f"{name} Tier Test")
        await itx.message.edit(content=f"Übernommen von {itx.user.mention}", view=None)
        await itx.followup.send(f"Test-Channel: {ch.mention}", ephemeral=True)


# ---------- Bot ----------
class Bot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=discord.Intents.default(),
                         allowed_mentions=discord.AllowedMentions.none())

    async def setup_hook(self):
        for view in (CloseView(), TicketView(), ApplyView(), CooldownView(),
                     RequestView(False), RequestView(True)):
            self.add_view(view)
        self.add_dynamic_items(Decision, Claim)
        await self.tree.sync()


bot = Bot()


@bot.tree.command(description="Erstellt Rollen, Channels und alle Panels (nur einmal nötig)")
@app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def setup(itx: discord.Interaction):
    await itx.response.defer(ephemeral=True, thinking=True)
    g = itx.guild
    staff, tester = await role(g, STAFF_ROLE), await role(g, TESTER_ROLE)
    for name, _ in KITS.values():
        await role(g, f"{name} Waitlist")
    for region in REGIONS:
        await role(g, region)

    readonly = {
        g.default_role: discord.PermissionOverwrite(send_messages=False),
        g.me: discord.PermissionOverwrite(view_channel=True, send_messages=True),
    }
    results_cat = await category(g, "🏆 EVALUATION RESULTS")
    await channel(g, RESULTS_CHANNEL, readonly, results_cat)

    async def panel(cat_name, name, e, view):
        cat = await category(g, cat_name)
        ch = await channel(g, name, readonly, cat)
        await ch.send(embed=e, view=view)
        return ch

    await panel("📄 SUPPORT", "📄｜support", embed("🎫 Tickets",
                "\n\n".join(f"{e} **{n}**\n└ {d}" for n, e, d in TICKETS.values())), TicketView())
    await panel("🖥️ TESTER APPLICATIONS", "🖥️｜tester-applications", embed(
        "⚔️ Tester Applications",
        "**Requirements**\n• Mindestens 2x LT3 oder höher\n• Aktiv in der Community\n"
        "• Du weißt, wie Tests ablaufen\n\n**Guidelines**\n• Ehrlich antworten\n"
        "• Alle Tiers angeben (Kit + Tier)\n• Keine Low-Effort-Bewerbungen"), ApplyView())

    req = await panel("🗡️ REQUEST TEST", "🗡️｜request-test", embed(
        "⚔️ Request Test",
        "1. Kit auswählen\n2. Region wählen (EU / NA / AS)\n3. IGN und Device eintragen\n"
        "Du bekommst die Waitlist-Rolle und ein Tester meldet sich."), RequestView(False, g))
    await req.send("Weitere Optionen:", view=CooldownView())
    adv = await panel("⚔️ ADVANCED TESTING", "⚔️｜advanced-tier-test", embed(
        "⚔️ Advanced Tier Testing",
        "Kit wählen, um ein Advanced Ticket zu öffnen.\nDu brauchst **LT3 oder höher** in dem Kit."),
        RequestView(True, g))
    await adv.send("Cooldown prüfen:", view=CooldownView())

    # Admin- und Waitlist-Channels in die passende Kategorie
    apply_cat = await category(g, "🖥️ TESTER APPLICATIONS")
    await channel(g, "applications-admin", private(g), apply_cat)
    for region in REGIONS:
        await channel(g, f"waitlist-{region.lower()}", private(g, tester), req.category)

    board_cat = await category(g, "🏆 LEADERBOARD")
    board = await channel(g, "🏆｜tester-leaderboard", readonly, board_cat)
    msg = await board.send(embed=leaderboard_embed())
    DB["leaderboard"] = [board.id, msg.id]
    save()
    await itx.followup.send(f"Fertig! Gib deinem Team die Rollen {staff.mention} und {tester.mention}.",
                            ephemeral=True)


def leaderboard_embed():
    top = sorted(DB["testers"].items(), key=lambda x: -x[1])[:10]
    text = "\n".join(f"**{i}.** <@{uid}> – **{n}** tests" for i, (uid, n) in enumerate(top, 1))
    return embed("🏆 All Time Testing Leaderboard", text or "Noch keine Tests.")


@bot.tree.command(description="Testergebnis eintragen")
@app_commands.guild_only()
@app_commands.describe(spieler="Getesteter Spieler", kit="Kit", score="z.B. 6-0", rang="Neuer Tier")
@app_commands.choices(kit=[app_commands.Choice(name=n, value=k) for k, (n, _) in KITS.items()],
                      rang=[app_commands.Choice(name=t, value=t) for t in TIERS])
async def result(itx: discord.Interaction, spieler: discord.Member, kit: app_commands.Choice[str],
                 score: str, rang: app_commands.Choice[str]):
    if not has_role(itx.user, TESTER_ROLE):
        return await itx.response.send_message("Nur Tester.", ephemeral=True)
    if spieler.id == itx.user.id:
        return await itx.response.send_message("Du kannst dich nicht selbst bewerten.", ephemeral=True)
    await itx.response.defer(ephemeral=True, thinking=True)
    p = player(spieler.id)
    previous = p["tiers"].get(kit.value, "Unranked")
    days = HT_COOLDOWN_DAYS if is_high(previous) else COOLDOWN_DAYS
    p["tiers"][kit.value] = rang.value
    p["cooldowns"][kit.value] = time.time() + days * 86400
    DB["testers"][str(itx.user.id)] = DB["testers"].get(str(itx.user.id), 0) + 1
    save()

    info = p["info"]
    e = discord.Embed(color=COLOR)
    e.set_author(name=f"{spieler.display_name}'s Test Results", icon_url=spieler.display_avatar.url)
    for name, value in (("Tester", itx.user.mention),
                        ("Kit", f"{kit_emoji(itx.guild, kit.value)} {kit.name}"),
                        ("Region", info.get("region", "?")), ("Username", info.get("ign", "?")),
                        ("Score", score[:100]), ("Previous Tier", previous),
                        ("Rank Earned", rang.value)):
        e.add_field(name=f"{name}:", value=str(value), inline=False)

    ch = discord.utils.get(itx.guild.text_channels, name=RESULTS_CHANNEL)
    if ch:
        await ch.send(spieler.mention, embed=e, allowed_mentions=discord.AllowedMentions(users=True))
    wait = discord.utils.get(spieler.roles, name=f"{kit.name} Waitlist")
    if wait:
        await spieler.remove_roles(wait)
    if DB["leaderboard"]:
        cid, mid = DB["leaderboard"]
        board = itx.guild.get_channel(cid)
        if board:
            try:
                await board.get_partial_message(mid).edit(embed=leaderboard_embed())
            except discord.NotFound:
                pass
    await itx.followup.send("Ergebnis gespeichert ✅", ephemeral=True)


if __name__ == "__main__":
    token_file = Path(__file__).with_name("token.txt")
    token = os.getenv("DISCORD_TOKEN") or (token_file.read_text().strip() if token_file.exists() else None)
    if not token:
        raise SystemExit("Kein Token: DISCORD_TOKEN setzen oder token.txt anlegen.")
    bot.run(token)
