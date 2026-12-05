"""'Steve, play a vine boom': requests spotted and played without the AI."""

import asyncio
import contextlib
import io
import unittest
from unittest import mock

import myinstants
import sound_requests

try:
    import discord  # noqa: F401
    import discord_bot
    import voice
    from test_soundboard import make_bot_and_guild, sound
    HAVE_DEPS = True
except Exception:          # discord.py / voice deps not installed
    HAVE_DEPS = False


class Parse(unittest.TestCase):
    def test_named_requests(self):
        # several of these are real voice transcripts from the live bot
        cases = {
            "play a Vine Boom.": "Vine Boom",
            "can you play the arbys sound please": "arbys",
            "play emotional damage on the soundboard": "emotional damage",
            "could you play the vine boom sound effect for us": "vine boom",
            "play bruh": "bruh",
            "Steve, play sad trombone": "sad trombone",
            "Jarvis play sad trombone": "sad trombone",
            # real transcripts that used to fall through to the AI
            "play oh you got to put some swaz on it grummet": "oh you got to put some swaz on it grummet",
            "play the sound. You got to put some swaz on it. Grummet.": "You got to put some swaz on it Grummet",
            "play extremely loud A H H H H H": "extremely loud AHHHHH",
        }
        for text, what in cases.items():
            self.assertEqual(sound_requests.parse(text), ("named", what), text)

    def test_random_requests(self):
        for text in ("Uh uh. , play a random my and sound", "player random sound on the soundboard",
                     "What the  can you play sound", "play me a sound", "play something", "play"):
            self.assertEqual(sound_requests.parse(text), ("random", None), text)

    def test_not_requests(self):
        for text in ("I want to play minecraft later", "play with me", "can you play some music",
                     "play a game with us", "what's the weather",
                     "so yesterday we were going to play the new map and everyone was there",
                     "we were all just sitting there and then he goes play it"):
            self.assertIsNone(sound_requests.parse(text), text)

    def test_norm_ignores_case_and_punctuation(self):
        self.assertEqual(sound_requests.norm("Arby's"), sound_requests.norm("arbys"))


@unittest.skipUnless(HAVE_DEPS, "discord.py / voice deps missing")
class MatchSoundPunctuation(unittest.TestCase):
    def test_apostrophe_and_spacing(self):
        sounds = [sound(1, "Arbys"), sound(2, "sad horn")]
        self.assertEqual(discord_bot.match_sound(sounds, "Arby's", fuzzy=False).id, 1)
        self.assertEqual(discord_bot.match_sound(sounds, "sadhorn").id, 2)


@unittest.skipUnless(HAVE_DEPS, "discord.py / voice deps missing")
class Handle(unittest.TestCase):
    def run_(self, coro):
        with contextlib.redirect_stdout(io.StringIO()):
            return asyncio.run(coro)

    def test_soundboard_name_plays_on_the_soundboard(self):
        bot, guild, channel = make_bot_and_guild(self)
        with mock.patch.object(myinstants, "fetch") as fetch:
            played, _ = self.run_(bot.handle_sound_request(guild, "play the airhorn"))
        self.assertEqual(played, "airhorn")
        self.assertEqual(channel.send_sound.await_args.args[0].name, "airhorn")
        fetch.assert_not_called()

    def test_other_names_come_from_myinstants(self):
        bot, guild, channel = make_bot_and_guild(self)
        bot.voice_mgr.queue_clip = mock.Mock()
        clip = (myinstants.Instant("VINE BOOM SOUND", "/media/sounds/vine-boom.mp3"), "/cache/vine-boom.mp3")
        with mock.patch.object(myinstants, "fetch", return_value=clip) as fetch:
            played, msg = self.run_(bot.handle_sound_request(guild, "play a vine boom"))
        fetch.assert_called_once_with("vine boom")
        self.assertEqual(played, "VINE BOOM SOUND")
        bot.voice_mgr.queue_clip.assert_called_once_with(guild.voice_client, "/cache/vine-boom.mp3")
        channel.send_sound.assert_not_awaited()
        # the AI shouldn't tack its own sound on right after
        self.assertTrue(self.run_(bot.auto_sound_names(guild)).requests_only)

    def test_not_found_says_so(self):
        bot, guild, _ = make_bot_and_guild(self)
        with mock.patch.object(myinstants, "fetch", side_effect=LookupError("none")):
            played, msg = self.run_(bot.handle_sound_request(guild, "play zzzqqq"))
        self.assertIsNone(played)
        self.assertIn("zzzqqq", msg)

    def test_random_plays_something(self):
        bot, guild, channel = make_bot_and_guild(self, lambda c: c["discord"].update(myInstants=False))
        played, _ = self.run_(bot.handle_sound_request(guild, "play a random sound"))
        self.assertIn(played, ("airhorn", "cricket"))
        channel.send_sound.assert_awaited_once()

    def test_ignored_when_not_a_request_or_not_in_voice(self):
        bot, guild, _ = make_bot_and_guild(self)
        self.assertIsNone(self.run_(bot.handle_sound_request(guild, "how are you")))
        bot, guild, _ = make_bot_and_guild(self, in_voice=False)
        self.assertIsNone(self.run_(bot.handle_sound_request(guild, "play the airhorn")))


@unittest.skipUnless(HAVE_DEPS, "discord.py / voice deps missing")
class VoiceSkipsTheAI(unittest.IsolatedAsyncioTestCase):
    async def test_request_is_played_and_the_ai_not_asked(self):
        vm = voice.VoiceManager.__new__(voice.VoiceManager)
        vm.brain = mock.Mock(ask=mock.AsyncMock())
        vm.broadcaster = mock.Mock(send=mock.AsyncMock())
        vm.sound_request = mock.AsyncMock(return_value=("VINE BOOM", "🔊 Playing **VINE BOOM**"))
        vm.speak = mock.Mock()
        vc = mock.Mock()
        with contextlib.redirect_stdout(io.StringIO()):
            await vm._reply("Homie", "play a vine boom", vc, 0)
        vm.brain.ask.assert_not_awaited()
        vm.speak.assert_not_called()          # the sound is the answer

    async def test_failed_request_is_spoken(self):
        vm = voice.VoiceManager.__new__(voice.VoiceManager)
        vm.brain = mock.Mock(ask=mock.AsyncMock())
        vm.broadcaster = mock.Mock(send=mock.AsyncMock())
        vm.sound_request = mock.AsyncMock(return_value=(None, 'Couldn\'t find a "zzz" sound.'))
        vm.speak = mock.Mock()
        with contextlib.redirect_stdout(io.StringIO()):
            await vm._reply("Homie", "play zzz", mock.Mock(), 0)
        vm.brain.ask.assert_not_awaited()
        vm.speak.assert_called_once()


@unittest.skipUnless(HAVE_DEPS, "discord.py / voice deps missing")
class MyInstantsOnly(unittest.TestCase):
    def run_(self, coro):
        with contextlib.redirect_stdout(io.StringIO()):
            return asyncio.run(coro)

    def test_soundboard_off_means_everything_comes_from_myinstants(self):
        bot, guild, channel = make_bot_and_guild(self, lambda c: c["discord"].update(useSoundboard=False))
        bot.voice_mgr.queue_clip = mock.Mock()
        # the AI is only offered MyInstants
        self.assertEqual(self.run_(bot.auto_sound_names(guild)), ["myinstants:"])
        clip = (myinstants.Instant("DJ AIRHORN", "/media/sounds/airhorn.mp3"), "/cache/airhorn.mp3")
        with mock.patch.object(myinstants, "fetch", return_value=clip) as fetch:
            played, _ = self.run_(bot.handle_sound_request(guild, "play the airhorn"))   # on the soundboard
            self.assertEqual(self.run_(bot.play_auto_sound(guild, "airhorn")), "/cache/airhorn.mp3")
        self.assertEqual(played, "DJ AIRHORN")
        self.assertEqual(fetch.call_count, 2)
        channel.send_sound.assert_not_awaited()


@unittest.skipUnless(HAVE_DEPS, "discord.py / voice deps missing")
class SoundsAreLogged(unittest.TestCase):
    def run_(self, coro):
        with contextlib.redirect_stdout(io.StringIO()):
            return asyncio.run(coro)

    def test_request_auto_and_random_sounds_land_in_the_activity_log(self):
        import ai
        bot, guild, _ = make_bot_and_guild(self)
        bot.voice_mgr.queue_clip = mock.Mock()
        clip = (myinstants.Instant("VINE BOOM SOUND", "/media/sounds/vine-boom.mp3"), "/cache/vine-boom.mp3")
        with mock.patch.object(discord_bot, "log_sound") as log, \
                mock.patch.object(myinstants, "fetch", return_value=clip):
            self.run_(bot.handle_sound_request(guild, "play a vine boom", "Sam"))
            self.run_(bot.play_auto_sound(guild, "myinstants: vine boom"))
            self.run_(bot.play_auto_sound(guild, "airhorn"))
        self.assertEqual([c.args for c in log.call_args_list], [
            (1, "request", "Sam", "play a vine boom", "VINE BOOM SOUND"),
            (1, "auto", "Steve", "vine boom", "VINE BOOM SOUND"),
            (1, "auto", "Steve", "airhorn", "airhorn"),
        ])

    def test_log_sound_writes_a_searchable_row(self):
        import json, tempfile
        from pathlib import Path
        import ai
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(ai, "HISTORY_PATH", Path(d) / "h.jsonl"):
                ai.log_sound(1, "random", "Steve", "random sound", "Sad Trombone")
                row = json.loads((Path(d) / "h.jsonl").read_text())
        self.assertEqual((row["key"], row["source"], row["sound"]), ("voice:1", "sound_random", "Sad Trombone"))
        self.assertIn("Sad Trombone", row["reply"])


@unittest.skipUnless(HAVE_DEPS, "discord.py / voice deps missing")
class RepeatsAreSwapped(unittest.TestCase):
    def run_(self, coro):
        with contextlib.redirect_stdout(io.StringIO()):
            return asyncio.run(coro)

    def test_a_name_the_ai_just_used_plays_a_popular_sound_instead(self):
        bot, guild, _ = make_bot_and_guild(self, lambda c: c["discord"].update(useSoundboard=False))
        clip = (myinstants.Instant("Gimme a break", "/media/sounds/g.mp3"), "/cache/g.mp3")
        pop = [myinstants.Instant("Bruh", "/media/sounds/bruh.mp3")]
        with mock.patch.object(myinstants, "fetch", return_value=clip), \
                mock.patch.object(myinstants, "popular", return_value=pop), \
                mock.patch.object(myinstants, "download", return_value="/cache/bruh.mp3"):
            first = self.run_(bot.play_auto_sound(guild, "gimme a break"))
            second = self.run_(bot.play_auto_sound(guild, "gimme a break"))
        self.assertEqual((first, second), ("/cache/g.mp3", "/cache/bruh.mp3"))
