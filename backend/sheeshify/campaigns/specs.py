"""The two campaign briefs ("The Clip Ship" audio campaigns), as the rules the pipeline follows."""
from __future__ import annotations

import re

CAMPAIGNS: dict[str, dict] = {
    "djtunez": {
        "name": "DJ Tunez",
        "release": "In Tunez We Trust, Vol. 1",
        "platform": "Instagram Reels",
        "summary": "GTA 6 night drives, club moments and streamers vibing. Stream audio muted, a DJ Tunez track "
                   "played over it.",
        "tracks": [
            {"name": "One Condition", "url": "https://www.instagram.com/reels/audio/1605073740163772?exln=MTZja25nNXNvZDZmZQ==",
             "file": "djtunez/one_condition.m4a", "source": "https://www.youtube.com/watch?v=vi0jLrYHyRg"},
            {"name": "Easy With Me", "url": "https://www.instagram.com/reels/audio/786789411068829?xtok=MXY3ajJ3NjNkeWQ4dQ==",
             "file": "djtunez/easy_with_me.m4a", "source": "https://www.youtube.com/watch?v=TqGxPZWjkKw"},
            {"name": "Na Money", "url": "https://www.instagram.com/reels/audio/39514931328150201/",
             "file": "djtunez/na_money.m4a", "source": "https://www.youtube.com/watch?v=3fitNTlQFDA"},
        ],
        "audio": "song",
        "audio_choices": ["song", "mute"],
        "min_len": 8, "default_len": 12, "max_len": 30,
        "formats": {
            "night_drive": {"label": "Night drive", "layout": "fill", "labels": ["night_drive"], "dark_only": True,
                            "want": "driving or riding a vehicle through the city at NIGHT: neon, highways, city lights"},
            "club": {"label": "Club moment", "layout": "fill", "labels": ["club"], "dark_only": True,
                     "want": "inside an in-game nightclub: dance floor, club lights, people vibing. Never a strip club"},
            "streamer_vibing": {"label": "Streamer vibing", "layout": "facecam_top", "labels": ["night_drive", "club", "day_drive"],
                                "needs_silence": True,
                                "want": "the streamer in the webcam dancing or vibing to music while in a car or club, "
                                        "mouth not talking"},
        },
        "required_tags": ["#djtunez"],
        "tags": ["#gta6", "#gtavi", "#vicecity"],
        "format_tags": {"night_drive": ["#nightdrive"], "club": ["#gta6club"], "streamer_vibing": ["#streamer"]},
        "text_bank": {
            "night_drive": ["gta 6 radio is peak", "pov: night drive in vice city with this beat on", "gta 6 radio is wild",
                            "i need this beat forever injected in my veins", "Dj tunez is too smooth"],
            "club": ["gta 6 clubs are something else 😭", "This is real afrobeats. in tunez we trust.",
                     "Forever an afroholic", "nah fr dj tunez might be the real smooth operator 😂"],
            "streamer_vibing": ["streamer caught vibing to this song 💀", "Dj tunez is too smooth", "Forever an afroholic"],
        },
        "caption": "{text}\n{track} · In Tunez We Trust, Vol. 1 · DJ Tunez\n{tags}",
        "rules": [
            "At least 8 seconds, opening on the strongest moment",
            "Original audio muted; attach one of the 3 tracks in Instagram (spread posts across all three)",
            "No sped up or slowed versions of the track",
            "No streamer talking in streamer clips, even muted",
            "On-screen text on every clip",
            "#djtunez plus GTA 6 hashtags; name the track and In Tunez We Trust, Vol. 1",
            "Never say or suggest the song is in GTA 6 or on its radio (permanent reject)",
            "No strip clubs, NSFW, politics, negativity, gossip or fake quotes",
            "Likes and comments ON; post once; no boosts or collab posts",
            "After 2,000 views, submit a screen recording of that video's analytics",
        ],
        "warnings": [
            "Payment needs the track attached inside Instagram. Upload the file ending in _silent and attach the "
            "sound there; the version with the song baked in does not count as using the sound.",
            "The brief contradicts itself on keeping the original audio. Most sections say mute it, so it is muted.",
        ],
        "audience": "Tier 1 + Tier 2, English only",
        "engagement": "0.9% under 25K views, 0.8% to 100K, 0.5% above",
    },
    "310babii": {
        "name": "310babii",
        "release": "Soak City (Do It)",
        "platform": "TikTok only",
        "summary": "GTA 6 swerving / drifting clips and NPC memes with “Soak City (Do It)” played over the muted stream.",
        "tracks": [{"name": "Soak City (Do It)", "url": "https://vt.tiktok.com/ZS9P5LVfLaFsv-kdjCA/",
                    "file": "310babii/soak_city_do_it.m4a", "source": "https://www.youtube.com/watch?v=Kvo3FaCNR4c"}],
        "audio": "song",
        "audio_choices": ["song", "mute"],
        "min_len": 8, "default_len": 11, "max_len": 30,
        "formats": {
            "drifting": {"label": "Swerving & drifting", "layout": "fill", "labels": ["day_drive", "night_drive"],
                         "high_motion": True,
                         "want": "a car sliding or drifting through corners, weaving through traffic, or a near miss"},
            "npc": {"label": "NPC meme", "layout": "fill", "labels": ["npc_moment", "on_foot"], "reactions": True,
                    "want": "a funny, weird or unhinged NPC moment: reaction, glitch or random behaviour. Not graphic violence"},
        },
        "required_tags": ["#gta6"],
        "tags": ["#gta", "#gtavi", "#vicecity", "#gta6gameplay"],
        "format_tags": {"drifting": ["#drift"], "npc": ["#npc", "#gtamemes", "#gta6memes"]},
        "text_bank": {
            "drifting": ["drifting in vice city hits different", "he really made that corner 😭", "this slide was too clean",
                         "weaving through vice city like it's nothing"],
            "npc": ["gta 6 npcs are not okay 😭", "bro the npcs in gta 6 💀", "this npc really did that", "nah what is he doing 😂"],
        },
        "caption": "{text}\n{tags}",
        "rules": [
            "At least 8 seconds, opening on the strongest moment",
            "Official 'Soak City (Do It)' sound attached in TikTok and clearly audible; no re-uploads or edits of it",
            "No other radio music in the clip's audio",
            "Your own on-screen text on every clip, matching the clip",
            "GTA hashtags that match the clip",
            "No NSFW, strip clubs, graphic or overly violent clips, politics or hate",
            "Likes and comments ON; TikTok only, post once",
            "After 2,000 views, submit that video's analytics",
        ],
        "warnings": [
            "Payment needs the official TikTok sound, and re-uploads are not paid. Upload the file ending in _silent and "
            "attach the sound in TikTok; the version with the song baked in does not count.",
            "The brief has two sound links. The first opens the original 'Soak City (Do It)' sound; the second could not "
            "be checked from here, so use the first.",
            "Beat matching is not automatic: change 'Song starts at' on a clip to line the drop up with the slide.",
        ],
        "audience": "Tier 1 majority + Tier 2, English only",
        "engagement": "0.9% under 25K views, 0.8% to 100K, 0.5% above",
    },
    "sonic": {
        "name": "Sonic Movies",
        "release": "Sonic the Hedgehog 1, 2 and 3",
        "platform": "Instagram Reels",
        "summary": "Finished fan edits from the three Sonic movies: a spoken line as the hook, quick cuts of one character or "
                   "theme, the film's own sound. Made from your local movie files.",
        "subject": "Sonic the Hedgehog movie fan edit",
        "builder": "montage",
        "source": "movies",
        "tracks": [],
        "audio": "film",
        "audio_choices": ["film"],
        "min_len": 10, "default_len": 15, "max_len": 30,
        "formats": {
            "shadow": {"label": "Shadow", "layout": "fill", "chars": ["shadow"], "films": [3],
                       "want": "Shadow the Hedgehog (Keanu Reeves) on screen: fighting, speaking, his entrance"},
            "robotnik": {"label": "Robotnik", "layout": "fill", "chars": ["robotnik"], "films": [1, 2, 3],
                         "want": "Dr. Robotnik / Ivo (Jim Carrey), or Gerald Robotnik: gags, speeches, schemes"},
            "super_sonic": {"label": "Super Sonic", "layout": "fill", "chars": ["super_sonic"], "films": [2, 3],
                            "want": "golden glowing Super Sonic in the finale: flying, fighting, powering up"},
            "tom_maddie": {"label": "Tom and Maddie", "layout": "fill", "chars": ["tom", "maddie"], "films": [1, 2, 3],
                           "want": "Tom and Maddie, Sonic's family on Earth (and Ozzy the dog): warm, funny family moments"},
            "wade": {"label": "Wade", "layout": "fill", "chars": ["wade"], "films": [1, 2, 3],
                     "want": "Deputy Wade Whipple being funny: his lines and gags"},
            "baby_longclaw": {"label": "Baby Sonic and Longclaw", "layout": "fill", "chars": ["longclaw", "baby_sonic"], "films": [1, 3],
                              "want": "Longclaw the owl protecting young Sonic, or little Sonic with her"},
            "tails": {"label": "Tails", "layout": "fill", "chars": ["tails"], "films": [2, 3],
                      "want": "Tails the fox: his best moments, flying, gadgets, lines"},
            "knuckles": {"label": "Knuckles", "layout": "fill", "chars": ["knuckles"], "films": [2, 3],
                         "want": "Knuckles the echidna (Idris Elba): his lines and fights, from rival to teammate"},
            "team_sonic": {"label": "Team Sonic", "layout": "fill", "chars": ["sonic", "tails", "knuckles"], "all": True, "films": [3],
                           "want": "Sonic, Tails and Knuckles together on screen"},
            "amy": {"label": "Amy", "layout": "fill", "chars": ["amy"], "films": [3],
                    "want": "Amy Rose, the pink hedgehog, in the post-credits scene of Sonic 3"},
            "fan_favorite": {"label": "Fan favorite", "layout": "fill", "chars": ["sonic", "robotnik", "tails", "knuckles", "shadow"],
                             "films": [1, 2, 3],
                             "want": "a scene fans quote and remix: a funny gag, a perfect line delivery or an epic heroic moment"},
            "agent_stone": {"label": "Agent Stone", "layout": "fill", "chars": ["agent_stone"], "films": [1, 2, 3],
                            "want": "Agent Stone, Robotnik's loyal right hand (the bald man in the dark suit)"},
            "gun": {"label": "G.U.N.", "layout": "fill", "chars": ["gun_soldier"], "films": [3],
                    "want": "the G.U.N. agency and its soldiers, the ones who kept Shadow locked away"},
            "shadow_maria": {"label": "Shadow and Maria", "layout": "fill", "chars": ["maria"], "films": [3],
                             "want": "young Maria and her bond with Shadow in the flashbacks of Sonic 3"},
        },
        "required_tags": ["#sonic"],
        "tags": ["#sonicmovie", "#sonicthehedgehog", "#sonic3"],
        "format_tags": {"shadow": ["#shadow"], "robotnik": ["#robotnik"], "super_sonic": ["#supersonic"], "tails": ["#tails"],
                        "knuckles": ["#knuckles"], "team_sonic": ["#teamsonic"], "amy": ["#amyrose"], "wade": ["#wade"],
                        "tom_maddie": ["#tomandmaddie"], "baby_longclaw": ["#longclaw"], "agent_stone": ["#agentstone"],
                        "gun": ["#gun"], "shadow_maria": ["#shadowandmaria"], "fan_favorite": ["#fanedit"]},
        "text_bank": {
            "shadow": ["shadow doesn't need an introduction", "the ultimate lifeform arrives", "shadow stole the whole movie"],
            "robotnik": ["robotnik is unmatched", "jim carrey as robotnik is perfect", "robotnik had the best lines"],
            "super_sonic": ["super sonic goes all out", "that super sonic moment 🔥", "super sonic hits different"],
            "tom_maddie": ["tom and maddie are the real heroes", "sonic's family on earth", "this family is so wholesome"],
            "wade": ["wade whipple, certified legend", "wade is the funniest part", "wade never misses"],
            "baby_longclaw": ["longclaw protecting little sonic", "baby sonic and longclaw", "longclaw always had his back"],
            "tails": ["tails is the best sidekick", "tails stole this scene", "tails to the rescue"],
            "knuckles": ["knuckles from rival to teammate", "idris elba as knuckles is perfect", "knuckles had the best lines"],
            "team_sonic": ["team sonic at last", "sonic, tails and knuckles together", "the team is finally complete"],
            "amy": ["amy rose in the post credits", "amy has arrived", "amy rose appears"],
            "fan_favorite": ["a scene fans still quote", "you know this line", "peak sonic movie moment"],
            "agent_stone": ["agent stone, the loyal right hand", "agent stone deserves more credit", "stone has seen it all"],
            "gun": ["g.u.n. keeping shadow locked away", "the agency behind shadow", "g.u.n. means business"],
            "shadow_maria": ["shadow and maria's bond", "maria and shadow, the flashback", "the shadow and maria story"],
        },
        "caption": "{text}\n{tags}",
        "rules": [
            "A finished edit of at least 10 seconds: dialog hook first, quick cuts, never a raw clip",
            "Footage from Sonic 1, 2 and 3 only. Nothing about upcoming or unannounced titles, rumors, leaks or theories",
            "No studio logos, ad language, links or calls to action; tag nobody",
            "Publicly available audio only. Check each platform's rules for movie dialogue before posting",
            "On-screen text is optional, but if present it must be about the character, scene or line shown",
            "Family friendly: no explicit lyrics, hate, sexual content, drugs or politics",
            "Never mock the cast, the films or other fans; never fake a reaction or review",
            "No AI generated video, images or voices of the cast or characters",
            "Write your own caption in your usual voice; do not copy another creator's edit or caption",
            "Post from your own account, likes and comments ON, once per platform, no boosts or collab posts",
            "After 2,000 views, submit a screen recording of that video's analytics (watch time, view graphs, locations)",
        ],
        "warnings": [
            "These are automatic first cuts. Watch each one: the AI picks the scenes by what it sees, so check that the "
            "character is right, there is no studio logo or credit text, and the cuts feel good. Re-render after editing the text.",
            "The brief asks for publicly available audio. The edits keep the movie's own dialogue and sound; if you want a "
            "trending sound under it, add it inside Instagram at low volume.",
            "Use the Game to Movie pillar by hand: it needs Sonic Adventure 2 footage, which is not in your movie folder.",
        ],
        "audience": "Tier 1 majority + Tier 2, English only",
        "engagement": "0.9% under 25K views, 0.8% to 100K, 0.5% above",
        "post_note": "Upload the file as it is. The film's dialogue and sound are in it. If you want music, add a public sound "
                     "inside Instagram and turn it down so the lines stay clear.",
    },
}

_DJ_ALLOWED_RADIO = ("gta 6 radio is peak", "gta 6 radio is crazy", "gta 6 radio is wild")
_SONG = r"(song|track|beat|music|tune|sound|dj|tunez|album|soak city|310)"
_IN_GAME = r"(radio|soundtrack|in[- ]?game|in the game|in gta|on gta|from gta|gta 6'?s)"
# brand safety: swearing, drugs, weapons, violence, sex and politics never go in on-screen text.
# Whole words only, so "class", "passing" or "assist" stay fine.
_BANNED = re.compile(
    r"\b(fuck\w*|f\*+\w*|shit\w*|bitch\w*|nigg\w*|ass|asses|asshole|damn|hell|crack(head)?s?|drugs?|weed|guns?|shoot\w*|shot|"
    r"kill\w*|dead|dies?|died|suicide|jump(s|ed|ing)? off|blood\w*|strippers?|strip club|nude\w*|naked|sex\w*|porn\w*|"
    r"trump|biden|elections?|vote\w*|israel|palestine)\b", re.I)


# the Sonic brief: nothing about upcoming titles, no ad language or calls to action, no official-partner talk
_UPCOMING = re.compile(
    r"(sonic\s*4|part\s*4|upcoming|unannounced|leak\w*|rumou?r\w*|theor(y|ies)|release date|coming soon|next (movie|film)|"
    r"sequel|spin-?off|knuckles (tv )?(series|show)|20(2[7-9]|3\d)|"
    r"link in bio|follow\w*|subscribe|like and|comment below|check out|buy|sponsor\w*|official partner|paramount|sega)", re.I)


def text_problem(campaign: str, text: str) -> str | None:
    """Why this on-screen text / caption line would break the brief, or None."""
    low = " ".join(text.lower().split())
    if not low:
        return "is empty"
    if _BANNED.search(low):
        return "is not brand safe"
    if campaign == "sonic":
        if _UPCOMING.search(low):
            return "mentions something the brief forbids (upcoming titles, rumors, links or calls to action)"
        if "http" in low or "www." in low or "@" in low:
            return "contains a link or a tag"
    if campaign == "djtunez":
        rest = low
        for phrase in _DJ_ALLOWED_RADIO:
            rest = rest.replace(phrase, " ")
        if "radio" in rest or "soundtrack" in rest:
            return "may suggest the song is on the GTA 6 radio"
        if re.search(rf"{_SONG}.*{_IN_GAME}|{_IN_GAME}.*{_SONG}", rest):
            return "may suggest the song is in GTA 6"
    return None


def hashtags(campaign: str, fmt: str) -> list[str]:
    spec = CAMPAIGNS[campaign]
    seen: list[str] = []
    for tag in spec["required_tags"] + spec["format_tags"].get(fmt, []) + spec["tags"]:
        if tag not in seen:
            seen.append(tag)
    return seen
