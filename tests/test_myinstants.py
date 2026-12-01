"""MyInstants sounds: search parsing, downloads, the AI's picks and playback."""

import asyncio
import contextlib
import io
import os
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from helpers import TempConfig

import ai
import myinstants

try:
    import discord  # noqa: F401
    import discord_bot
    import voice
    from test_soundboard import _Stub, make_bot_and_guild
    HAVE_DEPS = True
except Exception:          # discord.py / voice deps not installed
    HAVE_DEPS = False


# trimmed from a real https://www.myinstants.com/en/search/?name=vine+boom page
PAGE = """
<div class="instant">
<button class="small-button" onclick="play('/media/sounds/vine-boom.mp3', 'loader-81126', 'vine-boom-sound-70972')" title="Play VINE BOOM SOUND sound" type="button"></button>
<div id="loader-81126" class="loader"></div>
<a href="/en/instant/vine-boom-sound-70972/" class="instant-link link-secondary">VINE BOOM SOUND</a>
</div>
<div class="instant">
<button class="small-button" onclick="play('/media/sounds/bruh-sound-effect_WstdzdM.mp3', 'loader-297229', 'bruh')" type="button"></button>
<a href="/en/instant/bruh/" class="instant-link link-secondary">BRUH &amp; more</a>
</div>
<div class="instant">
<button class="small-button" onclick="play('/media/../../etc/passwd', 'x', 'y')" type="button"></button>
<a href="/en/instant/evil/" class="instant-link link-secondary">not a sound</a>
</div>
"""


class FakeResponse(io.BytesIO):
    def __init__(self, data=b"", url="https://www.myinstants.com/x"):
        super().__init__(data)
        self.url = url

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Parsing(unittest.TestCase):
    def test_results_pair_each_sound_with_its_title(self):
        self.assertEqual(myinstants.parse_results(PAGE), [
            myinstants.Instant("VINE BOOM SOUND", "/media/sounds/vine-boom.mp3"),
            myinstants.Instant("BRUH & more", "/media/sounds/bruh-sound-effect_WstdzdM.mp3"),
        ])

    def test_query_of(self):
        self.assertEqual(myinstants.query_of("myinstants: vine boom"), "vine boom")
        self.assertEqual(myinstants.query_of("MyInstants:bruh"), "bruh")
        self.assertIsNone(myinstants.query_of("myinstants:  "))
        self.assertIsNone(myinstants.query_of("airhorn"))
        self.assertIsNone(myinstants.query_of(None))

    def test_only_mp3s_under_media_sounds_are_sound_paths(self):
        self.assertTrue(myinstants.is_sound_path("/media/sounds/vine-boom.mp3"))
        for bad in ("/media/sounds/../x.mp3", "https://evil.example/x.mp3", "/media/sounds/x.exe",
                    "/media/images/x.mp3", "", None,
                    # encoded slashes / dot names would escape the cache folder once decoded
                    "/media/sounds/..%2F..%2Fevil.mp3", "/media/sounds/..%5Cevil.mp3",
                    "/media/sounds/%2Fetc%2Fevil.mp3", "/media/sounds/.hidden.mp3",
                    "/media/sounds/%2E%2E.mp3"):
            self.assertFalse(myinstants.is_sound_path(bad), bad)


class Downloads(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        myinstants._searches.clear()

    def test_downloads_once_then_uses_the_cache(self):
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse(b"ID3data")) as get:
            a = myinstants.download("/media/sounds/vine-boom.mp3", self.dir.name)
            b = myinstants.download("/media/sounds/vine-boom.mp3", self.dir.name)
        self.assertEqual(a, b)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.args[0].full_url,
                         "https://www.myinstants.com/media/sounds/vine-boom.mp3")
        with open(a, "rb") as f:
            self.assertEqual(f.read(), b"ID3data")

    def test_too_big_is_refused_and_leaves_nothing_behind(self):
        big = FakeResponse(b"x" * (myinstants.MAX_BYTES + 10))
        with mock.patch("urllib.request.urlopen", return_value=big):
            with self.assertRaises(ValueError):
                myinstants.download("/media/sounds/song.mp3", self.dir.name)
        self.assertEqual(os.listdir(self.dir.name), [])

    def test_never_downloads_other_paths(self):
        with mock.patch("urllib.request.urlopen") as get:
            with self.assertRaises(ValueError):
                myinstants.download("/media/../../secret.mp3", self.dir.name)
        get.assert_not_called()

    def test_encoded_traversal_never_downloads(self):
        with mock.patch("urllib.request.urlopen") as get:
            with self.assertRaises(ValueError):
                myinstants.download("/media/sounds/..%2F..%2Fevil.mp3", self.dir.name)
        get.assert_not_called()

    def test_redirect_off_myinstants_is_refused(self):
        away = FakeResponse(b"ID3", url="http://192.168.10.1/x.mp3")
        with mock.patch("urllib.request.urlopen", return_value=away):
            with self.assertRaises(ValueError):
                myinstants.download("/media/sounds/vine-boom.mp3", self.dir.name)
        self.assertEqual(os.listdir(self.dir.name), [])

    def test_fetch_takes_the_top_search_result(self):
        responses = [FakeResponse(PAGE.encode()), FakeResponse(b"ID3")]
        with mock.patch("urllib.request.urlopen", side_effect=responses) as get:
            instant, path = myinstants.fetch("Vine  Boom", self.dir.name)
        self.assertEqual(instant.name, "VINE BOOM SOUND")
        self.assertTrue(path.endswith("vine-boom.mp3"))
        self.assertIn("name=vine+boom", get.call_args_list[0].args[0].full_url)

    def test_fetch_nothing_found(self):
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse(b"<html></html>")):
            with self.assertRaises(LookupError):
                myinstants.fetch("zzzz no such sound", self.dir.name)

    def test_searches_are_cached(self):
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse(PAGE.encode())) as get:
            myinstants.search("vine boom")
            myinstants.search("VINE boom ")
        self.assertEqual(get.call_count, 1)


class Popular(unittest.TestCase):
    def setUp(self):
        myinstants._popular = None
        self.addCleanup(setattr, myinstants, "_popular", None)

    def test_both_pages_deduped_and_cached(self):
        pages = [FakeResponse(PAGE.encode()), FakeResponse(PAGE.encode())]
        with mock.patch("urllib.request.urlopen", side_effect=pages) as get:
            first = myinstants.popular()
            self.assertIs(myinstants.popular(), first)
        self.assertEqual(get.call_count, 2)
        self.assertEqual([i.name for i in first], ["VINE BOOM SOUND", "BRUH & more"])

    def test_failed_refresh_keeps_the_old_list(self):
        with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: FakeResponse(PAGE.encode())):
            old = myinstants.popular()
        myinstants._popular = (myinstants._popular[0] - myinstants.POPULAR_TTL - 1, old)
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            self.assertEqual(myinstants.popular(), old)
        myinstants._popular = None
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                myinstants.popular()


class BestMatch(unittest.TestCase):
    def test_prefers_titles_with_the_searched_words(self):
        results = [myinstants.Instant("Lаսghtеr", "/media/sounds/a.mp3"),     # tag-only match
                   myinstants.Instant("Dramatic Chipmunk", "/media/sounds/b.mp3")]
        self.assertEqual(myinstants.best_match("dramatic chipmunk", results).name, "Dramatic Chipmunk")

    def test_ties_keep_the_site_order(self):
        results = [myinstants.Instant("DJ Airhorn", "/media/sounds/a.mp3"),
                   myinstants.Instant("airhorn", "/media/sounds/b.mp3")]
        self.assertEqual(myinstants.best_match("airhorn", results).name, "DJ Airhorn")

    def test_no_real_title_match_is_no_match(self):
        results = [myinstants.Instant("If u have what it takes. Fun fair soundboard", "/media/sounds/a.mp3")]
        self.assertIsNone(myinstants.best_match("makes fun of it", results))
        self.assertIsNone(myinstants.best_match("zzz", results))
        with mock.patch.object(myinstants, "search", return_value=results):
            with self.assertRaises(LookupError):
                myinstants.fetch("makes fun of it")


class TagVariants(unittest.TestCase):
    """Models don't always write the tag exactly as asked."""

    def test_near_misses_still_play(self):
        for text in ("Nice! [sound: myinstants: vine boom]", "Nice! [sound: myinstants - vine boom]",
                     "Nice! [myinstants: vine boom]", "Nice! [sound: MyInstants vine boom]",
                     'Nice! [sound: myinstants: "vine boom"]', "Nice! (sound: myinstants: vine boom)",
                     "Nice! [sound=myinstants: vine boom]", "Nice! *[sound: myinstants: vine boom]*",
                     "Nice! [MyInstant - vine boom]", "Nice! [my instants vine boom]"):
            with self.subTest(text=text):
                self.assertEqual(ai.mark_sound_tag(text), ("Nice!", "myinstants: vine boom"))

    def test_ordinary_brackets_are_left_alone(self):
        for text in ("I said (sound check) earlier", "Find it on MyInstants (myinstants.com) ok",
                     "see [my notes] and (sounds good)"):
            with self.subTest(text=text):
                self.assertEqual(ai.mark_sound_tag(text), (text, None))

    def test_empty_tag_is_removed_without_a_sound(self):
        self.assertEqual(ai.mark_sound_tag("Ok [sound: ]"), ("Ok", None))


class SoundNote(unittest.TestCase):
    def test_requests_always_honoured(self):
        note = ai.sound_note(["airhorn", ai.MYINSTANTS])
        self.assertIn("When someone asks for a sound, always play it", note)
        self.assertIn("in most replies", note)

    def test_cooling_down_means_requests_only(self):
        names = ai.SoundNames(["airhorn", ai.MYINSTANTS])
        names.requests_only = True
        note = ai.sound_note(names)
        self.assertIn("always play it", note)
        self.assertIn("don't add one on your own right now", note)
        self.assertNotIn("in most replies", note)

    def test_discord_sounds_and_myinstants(self):
        note = ai.sound_note(["airhorn", ai.MYINSTANTS])
        self.assertIn("Server sounds: airhorn.", note)
        self.assertIn("meme sound works too", note)
        self.assertNotIn("myinstants:", note)

    def test_only_myinstants(self):
        note = ai.sound_note([ai.MYINSTANTS])
        self.assertNotIn("Server sounds", note)
        self.assertIn("meme sound works too", note)

    def test_no_myinstants(self):
        self.assertNotIn("MyInstants", ai.sound_note(["airhorn"]))


@unittest.skipUnless(HAVE_DEPS, "discord.py / voice deps missing")
class AutoPick(unittest.TestCase):
    def run_(self, coro):
        with contextlib.redirect_stdout(io.StringIO()):
            return asyncio.run(coro)

    def test_offered_even_without_discord_sounds(self):
        bot, guild, _ = make_bot_and_guild(self)
        guild.soundboard_sounds = []
        bot.fetch_soundboard_default_sounds = mock.AsyncMock(return_value=[])
        self.assertEqual(self.run_(bot.auto_sound_names(guild)), ["myinstants:"])

    def test_toggle_off(self):
        bot, guild, _ = make_bot_and_guild(self, lambda c: c["discord"].update(myInstants=False))
        self.assertNotIn("myinstants:", self.run_(bot.auto_sound_names(guild)))

    def test_pick_returns_the_clip_and_cools_down(self):
        bot, guild, channel = make_bot_and_guild(self)
        clip = (myinstants.Instant("Vine", "/media/sounds/vine-boom.mp3"), "/cache/vine-boom.mp3")
        with mock.patch.object(myinstants, "fetch", return_value=clip) as fetch:
            self.assertEqual(self.run_(bot.play_auto_sound(guild, "myinstants: vine boom")),
                             "/cache/vine-boom.mp3")
        fetch.assert_called_once_with("vine boom", None, True)   # the AI's picks vary
        channel.send_sound.assert_not_awaited()          # not Discord's soundboard
        self.assertTrue(self.run_(bot.auto_sound_names(guild)).requests_only)

    def test_failed_pick_plays_nothing(self):
        bot, guild, _ = make_bot_and_guild(self)
        with mock.patch.object(myinstants, "fetch", side_effect=OSError("offline")):
            self.assertIsNone(self.run_(bot.play_auto_sound(guild, "myinstants: vine boom")))
        self.assertFalse(self.run_(bot.auto_sound_names(guild)).requests_only)   # no cooldown

    def test_name_not_on_the_soundboard_is_searched_on_myinstants(self):
        bot, guild, channel = make_bot_and_guild(self)
        clip = (myinstants.Instant("Vine", "/media/sounds/vine-boom.mp3"), "/cache/vine-boom.mp3")
        with mock.patch.object(myinstants, "fetch", return_value=clip) as fetch:
            self.assertEqual(self.run_(bot.play_auto_sound(guild, "vine boom")), "/cache/vine-boom.mp3")
            self.assertIsNone(self.run_(bot.play_auto_sound(guild, "airhorn")))   # on the soundboard
        fetch.assert_called_once_with("vine boom", None, True)
        self.assertEqual(channel.send_sound.await_args.args[0].name, "airhorn")

    def test_command_registered_with_autocomplete(self):
        bot, _, _ = make_bot_and_guild(self)
        cmd = bot.tree.get_command("myinstants")
        self.assertTrue(cmd._params["sound"].required)
        self.assertIsNotNone(cmd._params["sound"].autocomplete)


@unittest.skipUnless(HAVE_DEPS, "discord.py / voice deps missing")
class RandomMix(unittest.TestCase):
    """Random sounds: half soundboard, half popular MyInstants."""

    BRUH = myinstants.Instant("BRUH", "/media/sounds/bruh.mp3")

    def setUp(self):
        self.popular = mock.patch.object(myinstants, "popular", return_value=[self.BRUH]).start()
        self.download = mock.patch.object(myinstants, "download", return_value="/cache/bruh.mp3").start()
        self.addCleanup(mock.patch.stopall)

    def make(self, myinstants_on=True):
        def tweak(c):
            c["discord"].update(randomSoundboard=True, randomSoundIntervalMinutes=1,
                                myInstants=myinstants_on)
        bot, guild, channel = make_bot_and_guild(self, tweak)
        bot.voice_mgr.queue_clip = mock.Mock()
        return bot, guild, channel

    def due_tick(self, bot, guild, pick=lambda seq: seq[-1]):
        with mock.patch.object(discord_bot.random, "choice", side_effect=pick), \
                contextlib.redirect_stdout(io.StringIO()):
            asyncio.run(bot.random_sound_tick([guild], now=0))
            asyncio.run(bot.random_sound_tick([guild], now=60))

    def test_can_pick_a_myinstants_sound(self):
        bot, guild, channel = self.make()
        self.due_tick(bot, guild)                       # last pool (MyInstants), last sound
        self.download.assert_called_once_with("/media/sounds/bruh.mp3")
        bot.voice_mgr.queue_clip.assert_called_once_with(guild.voice_client, "/cache/bruh.mp3")
        channel.send_sound.assert_not_awaited()

    def test_can_still_pick_a_soundboard_sound(self):
        bot, guild, channel = self.make()
        self.due_tick(bot, guild, pick=lambda seq: seq[0])
        channel.send_sound.assert_awaited_once()
        bot.voice_mgr.queue_clip.assert_not_called()

    def test_offline_falls_back_to_the_soundboard(self):
        self.popular.side_effect = OSError("offline")
        bot, guild, channel = self.make()
        self.due_tick(bot, guild)
        channel.send_sound.assert_awaited_once()

    def test_myinstants_off_means_soundboard_only(self):
        bot, guild, channel = self.make(myinstants_on=False)
        self.due_tick(bot, guild)
        self.popular.assert_not_called()
        channel.send_sound.assert_awaited_once()


@unittest.skipUnless(HAVE_DEPS, "discord.py / voice deps missing")
class ClipPlayback(unittest.IsolatedAsyncioTestCase):
    def make(self, tweak=None):
        tc = TempConfig(tweak)
        tc.start()
        self.addCleanup(tc.stop)
        with contextlib.redirect_stdout(io.StringIO()):
            vm = voice.VoiceManager(_Stub(), None, None)
        vm.loop = asyncio.get_running_loop()
        vm._play_file = mock.Mock()
        return vm, NS(is_connected=lambda: True, guild=NS(id=1))

    async def test_returned_clip_plays_in_the_cue_slot(self):
        vm, vc = self.make()
        vm.play_sound = mock.AsyncMock(return_value="/cache/vine-boom.mp3")
        with mock.patch("time.sleep") as sleep:
            await asyncio.to_thread(vm._play_cue, voice.SoundCue("myinstants: vine boom", pause=2), vc)
        vm._play_file.assert_called_once_with("/cache/vine-boom.mp3", vc, options="-t 10 -af volume=0.5",
                                                    before_options="-f mp3")
        sleep.assert_not_called()                         # the clip's own length is the wait

    async def test_soundboard_cue_still_pauses(self):
        vm, vc = self.make()
        vm.play_sound = mock.AsyncMock(return_value=None)
        with mock.patch("time.sleep") as sleep:
            await asyncio.to_thread(vm._play_cue, voice.SoundCue("airhorn", pause=2), vc)
        vm._play_file.assert_not_called()
        sleep.assert_called_once_with(2)

    async def test_clip_options_follow_config_and_stay_in_range(self):
        self.assertEqual(voice.clip_options({"myInstantsMaxSeconds": 4, "myInstantsVolume": 1}),
                         "-t 4 -af volume=1")
        self.assertEqual(voice.clip_options({"myInstantsMaxSeconds": 999, "myInstantsVolume": 50}),
                         "-t 60 -af volume=2")
        self.assertEqual(voice.clip_options({"myInstantsMaxSeconds": "x"}), "-t 10 -af volume=0.5")

    async def test_queue_clip_goes_through_the_tts_queue(self):
        vm, vc = self.make()
        vm._tts_queue = mock.Mock()
        vm.queue_clip(vc, "/cache/a.mp3")
        item, where = vm._tts_queue.put.call_args.args[0]
        self.assertIsInstance(item, voice.ClipCue)
        self.assertEqual((item.path, where), ("/cache/a.mp3", vc))


if __name__ == "__main__":
    unittest.main()


class TagFalseMatches(unittest.TestCase):
    def test_plain_my_instant_text_is_not_a_tag(self):
        text = "Sure thing (my instant noodles are better) anyway"
        self.assertEqual(ai.mark_sound_tag(text), (text, None))

    def test_spaced_my_instants_with_a_colon_still_counts(self):
        self.assertEqual(ai.mark_sound_tag("lol [my instants: vine boom]")[1], "myinstants: vine boom")
        self.assertEqual(ai.mark_sound_tag("lol [myinstants vine boom]")[1], "myinstants: vine boom")
        self.assertEqual(ai.mark_sound_tag("lol [my instants vine boom]")[1], "myinstants: vine boom")


class VariedPicks(unittest.TestCase):
    RESULTS = [myinstants.Instant("Sad Trombone", "/media/sounds/a.mp3"),
               myinstants.Instant("sad trombone fail", "/media/sounds/b.mp3"),
               myinstants.Instant("Sad Trombone (loud)", "/media/sounds/c.mp3"),
               myinstants.Instant("Price is right lose", "/media/sounds/d.mp3")]

    def setUp(self):
        myinstants._recent.clear()

    def test_varied_picks_rotate_through_the_matching_clips(self):
        with mock.patch.object(myinstants, "search", return_value=self.RESULTS), \
                mock.patch.object(myinstants, "download", side_effect=lambda p, f=None: p):
            got = {myinstants.fetch("sad trombone", vary=True)[0].path for _ in range(3)}
        self.assertEqual(got, {"/media/sounds/a.mp3", "/media/sounds/b.mp3", "/media/sounds/c.mp3"})

    def test_requests_still_get_the_best_match(self):
        with mock.patch.object(myinstants, "search", return_value=self.RESULTS), \
                mock.patch.object(myinstants, "download", side_effect=lambda p, f=None: p):
            got = {myinstants.fetch("sad trombone")[0].path for _ in range(3)}
        self.assertEqual(got, {"/media/sounds/a.mp3"})
