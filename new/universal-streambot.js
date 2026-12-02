registerPlugin({
    name: "Universal StreamBot",
    version: "0.5.8",
    description: "Universal multi-platform streaming and queue manager",
    author: "Universal StreamBot",
    requiredModules: ["http"],
    vars: [
        {
            name: "adminUID",
            title: "Authorized UIDs (comma/space separated; empty = everyone)",
            type: "string"
        }, {
            name: "maxQueue", title: "Queue limit (1-20)", type: "number", placeholder: "20"
        }, {
            name: "userQueueLimit", title: "Queued requests per user (1-10)", type: "number", placeholder: "5"
        }, {
            name: "disableSearch", title: "Disable music search", type: "checkbox"
        }, {
            name: "disableAutoLink", title: "Disable automatic link detection", type: "checkbox"
        }, {
            name: "disableAutoJoin", title: "Disable automatic channel joining", type: "checkbox"
        }
    ]
}, function(sinusbot, config) {

    var event = require("event");
    var engine = require("engine");
    var media = require("media");
    var audio = require("audio");
    var http = require("http");
    var backend = require("backend");
    var store = require("store");

    var endpoint = "http://127.0.0.1:18765";
    var secret = "REDACTED_SECRET";

    var queue = [];
    function bounded(value, fallback, max) {
        var n = Number(value);
        return n >= 1 && n <= max && Math.floor(n) === n ? n : fallback;
    }
    var maxQueue = bounded(config.maxQueue, 20, 20);
    var userQueueLimit = bounded(config.userQueueLimit, 5, 10);
    var lastRequests = {};
    var statusBusy = false;
    var lastPublished = "";
    var lastPublishAt = 0;

    function authorized(client) {
        if (!client) return false;
        var ids = String(config.adminUID || "").trim();
        return !ids || ids.split(/[\s,;]+/).indexOf(client.uid()) >= 0;
    }

    function cleanText(value) {
        return String(value || "").replace(/[\[\]\x00-\x1f\x7f]/g, " ")
            .replace(/https?:\/\/127\.0\.0\.1[^\s]*/gi, "[internal stream]").trim().substring(0, 180);
    }

    function label(item) {
        if (!item) return "";
        var m = item.meta || {};
        return cleanText(m.title || item.url.replace(/^(?:autosearch|scsearch1|ytsearch1|ytmsearch|dzsearch|tgsearch):/, ""));
    }

    function publish() {
        try {
            var bot = backend.getBotClient();
            if (!bot) return;
            var a = active;
            var m = a && a.meta || {};
            var state = a ? {id:a.id, generation:a.generation, title:label(a), artist:cleanText(m.artist || m.uploader),
                source:cleanText(m.source || "StreamBot"), duration:m.duration || null,
                position:a.position + (a.startedAt !== null && !a.paused ? Math.max(0, Math.floor((Date.now()-a.startedAt)/1000)) : 0),
                status:a.paused ? "Paused" : a.startedAt !== null ? "Playing" : "Preparing", queue:queue.length} : {id:"", status:"Stopped", queue:queue.length};
            var sig = JSON.stringify(state);
            if (sig === lastPublished && Date.now() - lastPublishAt < 5000) return;
            state.at = Date.now();
            store.setGlobal("universal-streambot:display:" + bot.uid(), state);
            lastPublished = sig; lastPublishAt = state.at;
        } catch(e) { }
    }

    function request(path, method, cb) {
        try {
            http.simpleRequest({method:method, url:endpoint + "/" + secret + path, timeout:12000}, function(err,res) {
                var value = null;
                if (!err && res && res.statusCode === 200) {
                    try { value = JSON.parse(res.data.toString()); } catch(e) {}
                }
                cb(value);
            });
        } catch(e) { cb(null); }
    }
    var active = null;
    var pending = false;
    var stopInProgress = false;
    var stopRequested = null;
    var counter = 0;

    function channelID(channel) {
        try {
            return channel ? String(channel.id()) : "";
        } catch (e) {
            return "";
        }
    }

    function currentChannelID() {
        try {
            return channelID(backend.getCurrentChannel());
        } catch (e) {
            return "";
        }
    }

    function makeContext(client, ev, reply) {

        var mode = ev ? Number(ev.mode) : 0;
        var target = null;

        try {
            if (mode === 2 && ev.channel) {
                target = ev.channel;
            } else {
                var channels = client.getChannels();
                target = channels && channels[0];
            }
        } catch (e) {}

        var targetID = channelID(target);

        return {
            mode: mode,
            targetID: targetID,

            uid: function() {
                return client.uid();
            },

            isSelf: function() {
                return client.isSelf();
            },

            chat: function(message) {

                if (mode === 2) {

                    if (!targetID ||
                        currentChannelID() !== targetID) {

                        engine.log(
                            "StreamBot: Original reply channel unavailable"
                        );

                        return false;
                    }

                    if (typeof reply === "function") {
                        return reply(message);
                    }

                    var channel =
                        backend.getChannelByID(targetID);

                    return channel
                        ? channel.chat(message)
                        : false;
                }

                if (typeof reply === "function") {
                    return reply(message);
                }

                if (mode === 1) {
                    return client.chat(message);
                }

                if (mode === 3) {
                    return backend.chat(message);
                }

                return false;
            }
        };
    }

    function notify(client, message) {
        try {
            client.chat("[b][color=#3498db]StreamBot[/color][/b] | " + message);
        } catch (e) {
            engine.log("StreamBot: Chat delivery failed");
        }
    }

    function displayURL(url) {
        return String(url)
            .replace(/[\[\]]/g, "")
            .substring(0, 100);
    }

    function normalizeURL(value) {
        var url = String(value || "").trim();

        var bb = url.match(
            /^\[URL(?:=([^\]]+))?\](.*?)\[\/URL\]$/i
        );

        if (bb) {
            url = bb[1] || bb[2];
        }

        return url.trim();
    }

    function spotifyURL(url) {
        return /^https:\/\/open\.spotify\.com(?::443)?\/(?:intl-[a-z]{2}(?:-[a-z]{2})?\/)?track\/[A-Za-z0-9]{22}\/?(?:[?#][^\x00-\x20\x7f\\]*)?$/i.test(url) && url.length <= 2048;
    }

    function appleURL(url) {
        if (url.length > 2048 || /[\x00-\x20\x7f\\]/.test(url)) return false;
        var m = url.match(/^https:\/\/music\.apple\.com(?::443)?\/[a-z]{2}\/(album|song)\/(?:[^/?#]+\/)?[1-9][0-9]{0,19}\/?(?:\?([^#]*))?(?:#.*)?$/i);
        if (!m) return false;
        var ids = (m[2] || "").split("&").filter(function(part) { return /^i=/.test(part); });
        return m[1].toLowerCase() === "album" ? ids.length === 1 && /^i=[1-9][0-9]{0,19}$/.test(ids[0]) : ids.length === 0;
    }

    function telegramURL(url) {
        return /^https:\/\/t\.me\/(?:s\/)?[A-Za-z][A-Za-z0-9_]{3,31}\/[1-9][0-9]{0,9}\/?$/i.test(url) && url.length <= 1024;
    }
    function mediaLimit(url) { return (telegramURL(url) || spotifyURL(url) || appleURL(url) || url.indexOf("tgsearch:") === 0) ? 1800 : 600; }
    function validURL(url) {
        var allowed =
            /^https:\/\/(?:www\.)?(?:instagram\.com|soundcloud\.com|tiktok\.com|twitch\.tv)(?::443)?(?:\/|$)|^https:\/\/(?:m\.soundcloud\.com|on\.soundcloud\.com|vm\.tiktok\.com|vt\.tiktok\.com|clips\.twitch\.tv)(?::443)?(?:\/|$)/i;

        var youtubeAllowed =
            /^https:\/\/(?:(?:www\.|m\.|music\.)?youtube\.com|youtu\.be)(?::443)?(?:\/|$)/i;

        return (allowed.test(url) || youtubeAllowed.test(url) || spotifyURL(url) || appleURL(url) || telegramURL(url)) &&
            url.length <= 2048 &&
            !/[\x00-\x20\\]/.test(url);
    }

    function cancelCurrent(callback) {
        var old = active;
        if (!old) { callback(true); return; }
        var tries = 0;
        function attempt() {
            tries++;
            request("/cancel?id=" + encodeURIComponent(old.id), "POST", function(result) {
                if (result && result.ok) {
                    if (active === old) active = null;
                    publish(); callback(true); return;
                }
                if (tries < 3) { setTimeout(attempt, 1000); return; }
                engine.log("StreamBot: Cancellation pending or failed");
                callback(false);
            });
        }
        attempt();
    }

    function ensureChannel(context, callback) {

        var targetID = context.targetID;

        if (!targetID) {
            notify(context, "Unable to find your channel.");
            callback(false);
            return;
        }

        if (currentChannelID() === targetID) {
            callback(true);
            return;
        }

        if (config.disableAutoJoin) {
            notify(context, "Auto-join disabled; join the bot channel first.");
            callback(false);
            return;
        }
        var deadline = Date.now() + 5000;

        try {
            var target =
                backend.getChannelByID(targetID);

            var bot = backend.getBotClient();

            if (!target || !bot) {
                notify(context, "Target channel unavailable.");
                callback(false);
                return;
            }

            notify(context, "Joining your channel...");

            bot.moveTo(target);

            engine.log(
                "StreamBot: Auto-join requested"
            );

        } catch (e) {
            notify(context, "Unable to join your channel.");
            engine.log("StreamBot: Auto-join failed");
            callback(false);
            return;
        }

        function checkMove() {

            if (currentChannelID() === targetID) {

                engine.log(
                    "StreamBot: Auto-join confirmed"
                );

                callback(true);
                return;
            }

            if (Date.now() >= deadline) {

                notify(context,
                    "Unable to join your channel. Check bot permissions."
                );

                engine.log(
                    "StreamBot: Auto-join timed out"
                );

                callback(false);
                return;
            }

            setTimeout(checkMove, 200);
        }

        checkMove();
    }

    function startInChannel(item, callback) {
        pending = true;
        ensureChannel(item.client, function(ok) {
            if (!ok || stopRequested || currentChannelID() !== item.client.targetID) {
                pending = false;
                if (callback) callback(false);
                return;
            }
            startPlayback(item, function(started) {
                pending = false;
                if (started) { if (callback) callback(true); return; }
                pending = true;
                try { media.stop(); } catch(e) {}
                cancelCurrent(function(cancelled) {
                    pending = false;
                    if (!cancelled) notify(item.client, "Cleanup failed. Use !stop.");
                    if (callback) callback(false);
                });
            });
        });
    }

    function streamURL(job, resume) {
        return endpoint + "/stream/" + job.ticket + "?id=" + job.id + "&g=" + job.generation +
            (resume ? "&resume=1&pos=" + job.position : "");
    }

    function startPlayback(item, callback) {
        var jobId = Date.now() + "_" + (++counter);
        var job = {id:jobId, url:item.url, client:item.client, generation:0,
            paused:false, position:0, startedAt:null, requestedAt:Date.now(), meta:null,
            lastStatus:Date.now(), ticket:"", silentSince:0, startRetries:0, loop:false};
        active = job;
        publish();
        request("/prepare?id=" + job.id + "&input=" + encodeURIComponent(job.url), "POST", function(result) {
            if (active !== job || stopRequested || !result || !/^[a-f0-9]{48}$/.test(result.ticket || "")) {
                callback(false); return;
            }
            job.ticket = result.ticket;
            var deadline = Date.now() + ((spotifyURL(job.url) || appleURL(job.url)) ? 1000000 : (telegramURL(job.url) || job.url.indexOf("tgsearch:") === 0 ? 750000 : (job.url.indexOf("dzsearch:") === 0 ? 220000 : (job.url.indexOf("autosearch:") === 0 ? 145000 : 100000))));
            function waitReady() {
                if (active !== job || stopRequested) { callback(false); return; }
                if (Date.now() >= deadline) {
                    notify(item.client, "Media preparation timed out.");
                    callback(false); return;
                }
                request("/status?id=" + job.id, "GET", function(status) {
                    if (active !== job || stopRequested) { callback(false); return; }
                    if (status && status.meta && status.meta.title) { job.meta = status.meta; publish(); }
                    if (status && (status.error || status.state === "missing" || status.state === "cancelled")) {
                        notify(item.client, "Track failed: " + failureText(status.error));
                        callback(false); return;
                    }
                    if (!status || !status.ready) { setTimeout(waitReady, 750); return; }
                    if (currentChannelID() !== job.client.targetID) {
                        notify(item.client, "Channel changed. Playback aborted."); callback(false); return;
                    }
                    job.requestedAt = Date.now();
                    job.lastStatus = Date.now();
                    try {
                        if (media.playURL(streamURL(job, false)) === false) {
                            // Let the watchdog retry once from the completed cache.
                            engine.log("StreamBot: Initial player rejected " + job.id);
                        }
                    } catch(e) { engine.log("StreamBot: Initial player error " + job.id); }
                    notify(item.client, "Playback requested: " + label(job) + (spotifyURL(job.url)
                        ? "\nSpotify request → " + cleanText(job.meta && job.meta.source || "selected provider") + " (approximate match" + (job.meta && job.meta.spotify_artist ? "" : "; artist unverified") + ")"
                        : (appleURL(job.url) ? "\nApple Music request → " + cleanText(job.meta && job.meta.source || "SoundCloud") + " (approximate match)" : "")));
                    engine.log("StreamBot: Playback requested " + job.id);
                    callback(true);
                });
            }
            waitReady();
        });
    }

    function confirmPlaying(job) {
        try {
            if (!job.paused && audio.isPlaying() && matchesTrack(media.getCurrentTrack(), job)) {
                if (job.startedAt === null) {
                    job.startedAt = Date.now();
                    engine.log("StreamBot: Track started (player state) " + job.id);
                }
                return true;
            }
        } catch(e) {}
        return false;
    }

    function retryStart(job) {
        if (job.startRetries || active !== job || pending || job.paused || stopRequested || stopInProgress) return;
        if (currentChannelID() !== job.client.targetID) { failActive("Channel changed"); return; }
        // Never interrupt an unrelated native track to retry a StreamBot job.
        try { if (audio.isPlaying()) return; } catch(e) { return; }
        pending = true;
        job.startRetries++;
        job.generation++;
        job.requestedAt = Date.now();
        job.silentSince = 0;
        try {
            media.stop();
            engine.log("StreamBot: Retrying cached playback " + job.id);
            notify(job.client, "Retrying playback from cache...");
            media.playURL(streamURL(job, job.position > 0));
        } catch(e) { engine.log("StreamBot: Cached retry rejected " + job.id); }
        finally { pending = false; }
    }

    function failActive(reason) {
        if (!active || pending || stopRequested || stopInProgress) return;
        var job = active;
        notify(job.client, "Track failed: " + reason + ". Skipping.");
        engine.log("StreamBot: Recovering failed track " + job.id);
        transition(job.client, "skip", null);
    }

    function failureText(code) {
        var labels = {deezer_unavailable:"No approved Deezer track available",apple_unavailable:"Apple Music metadata unavailable",telegram_unavailable:"Telegram media unavailable, protected, too large (100 MB), or session unavailable",spotify_unavailable:"Spotify metadata unavailable. Try !p ARTIST SONG", youtube_limited:"YouTube temporarily limited (5 minute cooldown)", youtube_auth:"YouTube cookies need attention", unavailable:"Media unavailable", conversion_failed:"Audio conversion failed", download_failed:"Download failed", no_audio:"No audio received"};
        return labels[code] || "Media processing failed";
    }

    setInterval(function() {
        publish();
        var job = active;
        if (!job) { playNext(); return; }
        if (pending || stopRequested || stopInProgress || statusBusy) return;
        statusBusy = true;
        request("/status?id=" + job.id, "GET", function(result) {
            statusBusy = false;
            if (active !== job || pending || stopRequested || stopInProgress) return;
            if (!result) {
                if (Date.now() - job.lastStatus > 30000) failActive("Engine unreachable");
                return;
            }
            job.lastStatus = Date.now();
            if (result.meta && result.meta.title) {
                var first = !job.meta || !job.meta.title;
                job.meta = result.meta;
                if (first) notify(job.client, "Now selected: " + label(job));
                publish();
            }
            if (result.state === "failed") { failActive(failureText(result.error)); return; }
            if (result.state === "missing" || result.state === "cancelled") { failActive("Stream cache unavailable"); return; }
            if (!job.paused && job.startedAt === null) {
                if (confirmPlaying(job)) { publish(); return; }
                var elapsed = Date.now() - job.requestedAt;
                if (result.state === "done" && elapsed >= 10000 && !job.startRetries && !audio.isPlaying()) {
                    retryStart(job); return;
                }
                if (elapsed > (job.startRetries ? 20000 : 110000)) {
                    failActive("Playback start timed out"); return;
                }
            }
            if (!job.paused && job.startedAt !== null) {
                if (confirmPlaying(job)) job.silentSince = 0;
                else if (!job.silentSince) job.silentSince = Date.now();
                else if (Date.now() - job.silentSince > 8000) failActive("Playback ended unexpectedly");
            }
        });
    }, 2500);

    function pausePlayback(client) {

        if (pending || stopRequested || stopInProgress) {
            notify(client, "Playback is busy. Please retry.");
            return;
        }

        if (!active) {
            notify(client, "Nothing is playing.");
            return;
        }

        if (active.paused) {
            notify(client, "Playback is already paused.");
            return;
        }

        if (active.startedAt === null) {
            notify(client, "Track is still preparing.");
            return;
        }

        var job = active;

        var position = job.position + Math.max(
            0,
            (Date.now() - job.startedAt) / 1000
        );

        job.position = Math.min(
            mediaLimit(job.url)-1,
            Math.floor(position)
        );

        job.paused = true;

        try {

            if (media.stop() === false) {

                job.paused = false;
                notify(client, "Unable to pause playback.");
                return;
            }

        } catch (e) {

            job.paused = false;
            notify(client, "Unable to pause playback.");
            return;
        }

        job.startedAt = null;

        notify(client,
            "[color=#f1c40f]Playback paused[/color]" +
            " at " + job.position + "s" +
            "\nUse !resume to continue."
        );

        engine.log(
            "StreamBot: Paused at " + job.position + "s"
        );
    }

    function resumePlayback(client) {

        if (pending || stopRequested || stopInProgress) {
            notify(client, "Playback is busy. Please retry.");
            return;
        }

        if (!active || !active.paused) {
            notify(client, "No paused track.");
            return;
        }

        if (audio.isPlaying()) {
            notify(client, "Another player is active.");
            return;
        }

        var job = active;

        pending = true;

        ensureChannel(job.client, function(ok) {

            if (!ok || stopRequested || active !== job) {
                pending = false;
                return;
            }

            job.generation++;
            job.startedAt = null;

            var resumeURL = streamURL(job, true);
            job.requestedAt = Date.now();
            job.silentSince = 0;
            job.startRetries = 0;

            job.paused = false;

            try {

                if (media.playURL(resumeURL) === false) {
                    throw new Error("Resume rejected");
                }

                pending = false;

                notify(client,
                    "[color=#2ecc71]Playback resumed[/color]" +
                    " from " + job.position + "s"
                );

                engine.log(
                    "StreamBot: Resume requested at " +
                    job.position + "s"
                );

            } catch (e) {

                pending = false;
                job.paused = true;

                notify(client,
                    "Unable to resume. Use !stop or !skip."
                );

                engine.log("StreamBot: Resume failed");
            }
        });
    }

    function timeText(sec) {
        return Math.floor(sec / 60) + ":" + (sec % 60 < 10 ? "0" : "") + sec % 60;
    }

    function restartCached(job, position) {
        job.generation++;
        job.position = position;
        job.startedAt = null;
        job.requestedAt = Date.now();
        job.silentSince = 0;
        job.startRetries = 0;
        job.paused = false;
        try {
            // A rejected start is handled by the existing bounded watchdog.
            media.playURL(streamURL(job, true));
        } catch(e) { engine.log("StreamBot: Cached restart rejected " + job.id); }
        publish();
    }

    function seekPlayback(client, value) {
        if (pending || stopRequested || stopInProgress) {
            notify(client, "Playback is busy. Please retry."); return;
        }
        var job = active;
        if (!job || (!job.paused && job.startedAt === null)) {
            notify(client, "No ready track to seek."); return;
        }
        var pos;
        if (/^\d{1,4}$/.test(value)) pos = Number(value);
        else if (/^\d{1,2}:[0-5]\d$/.test(value)) {
            var parts = value.split(":"); pos = Number(parts[0])*60 + Number(parts[1]);
        } else { notify(client, "Use !seek SECONDS or MM:SS."); return; }
        if (pos >= mediaLimit(job.url) || (job.meta && job.meta.duration && pos >= job.meta.duration)) {
            notify(client, "Seek position is outside the track."); return;
        }
        pending = true;
        request("/status?id=" + job.id, "GET", function(result) {
            if (active !== job || stopRequested || stopInProgress) { pending = false; return; }
            var needed = result && result.state === "done" ? 4096 : 131072;
            if (!result || result.error || !result.ready || Number(result.bytes || 0) - pos*16000 < needed) {
                pending = false;
                notify(client, "That position is not available in the audio cache yet."); return;
            }
            if (job.paused) {
                job.position = pos; pending = false; publish();
                notify(client, "Paused position: " + timeText(pos) + ". Use !resume."); return;
            }
            if (currentChannelID() !== job.client.targetID || !confirmPlaying(job)) {
                pending = false; notify(client, "Current playback changed. Seek cancelled."); return;
            }
            try {
                if (media.stop() === false) throw new Error("stop rejected");
            } catch(e) { pending = false; notify(client, "Unable to seek."); return; }
            restartCached(job, pos);
            pending = false;
            notify(client, "Seek requested: " + timeText(pos));
            engine.log("StreamBot: Seek " + job.id + " position: " + pos);
        });
    }

    function volumeControl(client, value) {
        if (!value) { notify(client, "Volume: " + audio.getVolume() + "%"); return; }
        if (!/^\d{1,3}$/.test(value) || Number(value) > 100) {
            notify(client, "Use !v 0-100."); return;
        }
        try {
            if (audio.setVolume(Number(value)) === false) throw new Error("volume rejected");
            notify(client, "Volume: " + audio.getVolume() + "%");
        } catch(e) { notify(client, "Unable to change volume."); }
    }

    function loopControl(client, value) {
        if (!active || stopRequested || stopInProgress || pending) {
            notify(client, "No ready track to loop."); return;
        }
        if (value && value !== "on" && value !== "off") {
            notify(client, "Use !loop [on/off]."); return;
        }
        active.loop = value ? value === "on" : !active.loop;
        notify(client, "Track loop: " + (active.loop ? "ON" : "OFF"));
    }

    function requestStop(client) {

        queue = [];

        if (stopRequested || stopInProgress) {
            notify(client, "Stopping playback...");
            return;
        }

        stopRequested = client;

        function finishStop() {

            if (pending) {
                setTimeout(finishStop, 200);
                return;
            }

            var requester = stopRequested;
            stopRequested = null;

            transition(requester, "stop", null);
        }

        if (pending) {
            notify(client,
                "Cancelling current preparation..."
            );
        }

        finishStop();
    }

    function playNext() {
        if (pending || stopRequested || stopInProgress ||
            active || queue.length === 0 || audio.isPlaying()) {
            return;
        }

        var item = queue.shift();

        startInChannel(item, function(ok) {

            if (!ok && !stopRequested && !stopInProgress) {
                notify(item.client, "Unable to play this request. Skipping.");
                if (!active) setTimeout(playNext, 200);
            }
        });
    }

    function transition(client, mode, item) {
        if (pending) {
            notify(client, "Another request is being processed.");
            return;
        }

        pending = true;
        stopInProgress = mode === "stop";
        if (active && mode !== "natural") active.loop = false;

        try {
            if (mode !== "natural") {
                media.stop();
            }

            cancelCurrent(function(ok) {
                pending = false;
                stopInProgress = false;

                if (!ok) {
                    notify(client,
                        "Previous job is still stopping. Please retry."
                    );
                    return;
                }

                if (mode === "stop") {
                    notify(client, "Playback stopped. Queue cleared.");
                    return;
                }

                if (mode === "replace") {
                    startInChannel(item);
                    return;
                }

                if (queue.length > 0) {
                    playNext();
                } else {
                    notify(client, "Queue finished.");
                }
            });

        } catch (e) {
            pending = false;
            stopInProgress = false;
            notify(client, "Playback transition failed.");
            engine.log("StreamBot: Transition failed");
        }
    }

    function matchesTrack(track, job) {
        if (!track || !job) {
            return false;
        }

        var prefix = streamURL(job, false);

        var urls = [];

        try {
            urls.push(track.url());
        } catch (e) {}

        try {
            urls.push(track.sourceURL());
        } catch (e) {}

        for (var i = 0; i < urls.length; i++) {
            if (String(urls[i]) === prefix || String(urls[i]).indexOf(prefix + "&") === 0) {
                return true;
            }
        }

        return false;
    }

    event.on("track", function(track) {
        if (active && matchesTrack(track, active)) {
            if (!active.paused && active.startedAt === null) {
                active.startedAt = Date.now();
            }

            engine.log("StreamBot: Track started " + active.id);
        }
    });

    event.on("trackEnd", function(track) {
        if (pending || !active || active.paused) {
            return;
        }

        if (!matchesTrack(track, active)) {
            engine.log("StreamBot: Ignored unmatched trackEnd");
            return;
        }

        var ended = active;
        if (ended.startedAt === null) {
            engine.log("StreamBot: Early trackEnd; awaiting cached retry " + ended.id);
            return;
        }
        engine.log("StreamBot: Track ended " + ended.id);
        pending = true;
        request("/status?id=" + ended.id, "GET", function(result) {
            pending = false;
            if (active !== ended || stopRequested || ended.paused) return;
            if (result && result.error) notify(ended.client, "Track failed: " + failureText(result.error));
            // Never repeat a failed or prematurely ended stream. The complete cache
            // is required; compare elapsed playback with encoded duration.
            var elapsed = Math.max(0, (Date.now() - ended.startedAt) / 1000);
            var duration = result ? Number(result.bytes || 0) / 16000 : 0;
            if (ended.loop && result && result.state === "done" && !result.error &&
                duration >= 1 && elapsed >= 0.75 && ended.position + elapsed >= duration - 3 &&
                currentChannelID() === ended.client.targetID && !audio.isPlaying()) {
                pending = true;
                restartCached(ended, 0);
                pending = false;
                engine.log("StreamBot: Loop restarted " + ended.id);
                return;
            }
            transition(ended.client, "natural", null);
        });
    });

    function handleCommand(client, text) {

        if (!client || client.isSelf()) {
            return;
        }

        text = String(text || "").trim();
        var command = text.split(/\s+/)[0].toLowerCase();

        var commands = [
            "!usseek",
            "!usvolume",
            "!usloop",
            "!uspause",
            "!usresume",
            "!usplay", "!usps", "!uspy", "!uspym", "!uspd", "!uspt",
            "!usadd",
            "!usqueue",
            "!usskip",
            "!usstop",
            "!usclear",
            "!usnp",
            "!ushelp",
            "!uswhoami"
        ];

        if (commands.indexOf(command) === -1) {
            return;
        }

        if (command === "!uswhoami") {
            notify(client, "Your UID: " + client.uid());
            return;
        }

        if (!authorized(client)) {
            notify(client, "Access denied."); return;
        }
        // In open mode, destructive controls are limited to the bot's channel.
        if (!String(config.adminUID || "").trim() &&
            ["!uspause","!usresume","!usstop","!usclear","!usskip","!usseek","!usvolume","!usloop"].indexOf(command) >= 0 &&
            client.targetID !== currentChannelID()) {
            notify(client, "Join the bot channel to control playback."); return;
        }

        if (command === "!ushelp") {
            notify(client,
                "\n[b]Universal StreamBot v0.5.8[/b]\n" +
                "!play / !p LINK or SONG NAME - Play or enqueue\n" +
                "!add LINK or SONG NAME - Add to queue\n" +
                "!pd SONG - Approved Deezer tracks only\n" +
                "!pt SONG - Approved Telegram posts only\n" +
                "!ps SONG - SoundCloud only\n" +
                "!py SONG - YouTube only\n" +
                "!pym SONG - YouTube Music only\n" +
                "!queue / !q - Show queue\n" +
                "!skip / !s - Next track\n" +
                "!stop - Stop and clear queue\n" +
                "!clear - Clear queue only\n" +
                "!np - Current media\n" +
                "!pause - Pause playback\n" +
                "!resume - Resume playback\n" +
                "!seek SECONDS or MM:SS - Seek cached audio\n" +
                "!v [0-100] - Volume\n" +
                "!loop [on/off] - Repeat current track\n" +
                "!uid - Show UID\n" +
                "Default search / Spotify: SoundCloud first, then YouTube\n" +
                "Apple Music preview: metadata lookup, SoundCloud candidate only\n" +
                "Telegram: public channel post links, max 100 MB / 30 minutes\n" +
                "Send a supported URL to play or enqueue\n" +
                "Smart Reply and Auto Join enabled"
            );
            return;
        }

        if (command === "!usqueue") {
            if (queue.length === 0) {
                notify(client, "Queue is empty.");
                return;
            }

            var message = "\n[b]Queue (" + queue.length + ")[/b]\n";

            for (var i = 0; i < queue.length; i++) {
                message += (i + 1) + ". " +
                    label(queue[i]) + "\n";

                if ((i + 1) % 5 === 0 ||
                    i === queue.length - 1) {

                    notify(client, message);
                    message = "\n";
                }
            }
            return;
        }

        if (command === "!usnp") {
            notify(client, active
                ? "[b]Current request[/b]\n" +
                    label(active) + (active.meta && active.meta.artist ? "\nArtist: " + cleanText(active.meta.artist) : active.meta && active.meta.uploader ? "\nUploader: " + cleanText(active.meta.uploader) : "") +
                    (active.meta && active.meta.source ? "\nSource: " + cleanText(active.meta.source) : "") +
                    (spotifyURL(active.url) ? "\nRequested via Spotify (approximate match)" + (active.meta && active.meta.spotify_title ? "\nRequested title: " + cleanText(active.meta.spotify_title) : "") + "\n" + cleanText(active.meta && active.meta.spotify_url || active.url) : "") +
                    (active.meta && active.meta.duration ? "\nDuration: " + Math.floor(active.meta.duration) + "s" : "") +
                    (active.loop ? "\nLoop: ON" : "\nLoop: OFF") +
                    (active.paused
                        ? "\nStatus: Paused at " +
                          active.position + "s"
                        : active.startedAt === null ? "\nStatus: Preparing" : "\nStatus: Playing")
                : "No StreamBot track selected."
            );
            return;
        }

        var controlArg = text.substring(command.length).trim();
        if (command === "!usseek") { seekPlayback(client, controlArg); return; }
        if (command === "!usvolume") { volumeControl(client, controlArg); return; }
        if (command === "!usloop") { loopControl(client, controlArg.toLowerCase()); return; }

        if (command === "!uspause") {
            pausePlayback(client);
            return;
        }

        if (command === "!usresume") {
            resumePlayback(client);
            return;
        }

        if (command === "!usstop") {
            requestStop(client);
            return;
        }

        if (stopRequested || stopInProgress) {
            notify(client, "Stopping playback...");
            return;
        }

        var queueRequest =
            command === "!usplay" ||
            command === "!usadd" || ["!usps", "!uspy", "!uspym", "!uspd", "!uspt"].indexOf(command) >= 0;

        if (pending &&
            (!queueRequest || stopInProgress)) {

            notify(client,
                "Another request is being processed."
            );

            return;
        }

        if (command === "!usclear") {
            queue = [];
            notify(client, "Queue cleared.");
            return;
        }

        if (command === "!usskip") {
            if (!active && queue.length === 0) {
                notify(client, "Nothing to skip.");
                return;
            }

            transition(client, "skip", null);
            return;
        }

        var url = normalizeURL(
            text.substring(command.length)
        );

        if (/(?:^https:\/\/(?:open\.spotify\.com|spotify\.link|spoti\.fi)(?:[/:?#]|$)|^spotify:)/i.test(url) && !spotifyURL(url)) {
            notify(client, "Use a full Spotify track link (open.spotify.com/track/...). Albums, playlists and short links are not supported.");
            return;
        }
        if (/^https:\/\/music\.apple\.com(?:[/:?#]|$)/i.test(url) && !appleURL(url)) { notify(client, "Use a full Apple Music song link, not an album or playlist."); return; }
        if (/^https:\/\/t\.me(?:[/:?#]|$)/i.test(url) && !telegramURL(url)) { notify(client, "Use a public Telegram channel post link: https://t.me/channel/123"); return; }
        var providers = {"!usps":"scsearch1:", "!uspy":"ytsearch1:", "!uspym":"ytmsearch:", "!uspd":"dzsearch:", "!uspt":"tgsearch:"};
        var explicit = providers[command];
        if (explicit && validURL(url)) { notify(client, "Use a song name with this search command; use !p for links."); return; }
        if (!validURL(url)) {
            if (config.disableSearch || url.length < 2 || url.length > 150 || /[\x00-\x1f\x7f]/.test(url) ||
                /(?:https?:|:\/\/|\[URL|^www\.|^(?:auto|sc|yt|ytm|dz|tg)search)/i.test(url)) {
                notify(client, "Invalid URL or search. Use !play LINK or SONG NAME.");
                return;
            }
            url = (explicit || "autosearch:") + url;
        }

        if (config.disableSearch && (spotifyURL(url) || appleURL(url))) { notify(client, "Music search is disabled; metadata lookup is unavailable."); return; }
        if (!client.targetID) { notify(client, "Unable to find your channel."); return; }
        var uid = client.uid();
        var now = Date.now();
        Object.keys(lastRequests).forEach(function(k) { if (now - lastRequests[k] > 60000) delete lastRequests[k]; });
        if (lastRequests[uid] && now - lastRequests[uid] < 2000) {
            notify(client, "Please wait 2 seconds between requests."); return;
        }
        var count = queue.filter(function(x) { return x.client.uid() === uid; }).length;
        if (count >= userQueueLimit) { notify(client, "Your queue limit has been reached."); return; }
        lastRequests[uid] = now;
        var item = {
            url: url,
            client: client
        };

        if (!pending &&
            !active &&
            audio.isPlaying()) {

            notify(client,
                "Another player is active. Stop it first."
            );

            return;
        }

        if (queue.length >= maxQueue) {
            notify(client, "Queue is full.");
            return;
        }

        queue.push(item);

        notify(client,
            "[color=#2ecc71]Added to queue[/color]\n" +
            label(item) + "\nPosition: " + queue.length
        );

        engine.log(
            "StreamBot: Media queued. Queue size: " +
            queue.length
        );

        if (!pending && !active) {
            playNext();
        }

        return;
    }

    event.on("chat", function(ev) {

        if (!ev.client || ev.client.isSelf()) {
            return;
        }

        // Accept channel and private chat only.
        if (Number(ev.mode) !== 1 &&
            Number(ev.mode) !== 2) {
            return;
        }

        if (config.disableAutoLink || !authorized(ev.client)) {
            return;
        }

        var text = String(ev.text || "").trim();

        if (!text || text.charAt(0) === "!") {
            return;
        }

        var url = normalizeURL(text);

        if (!validURL(url)) {
            return;
        }

        var context = makeContext(
            ev.client, ev, null
        );

        if (!context.targetID) {
            notify(context,
                "Unable to find your channel."
            );
            return;
        }

        engine.log(
            "StreamBot: Automatic URL detected"
        );

        handleCommand(
            context,
            "!usadd " + url
        );
    });

    event.on("load", function() {

        var command = require("command");

        if (!command ||
            typeof command.createCommand !== "function") {

            engine.log(
                "StreamBot: command.js library unavailable"
            );

            return;
        }

        var commands = [
            ["play", "Play or enqueue a URL or song name", true],
            ["pd", "Search approved Deezer tracks", true],
            ["pt", "Search approved Telegram posts", true],
            ["ps", "Search SoundCloud only", true],
            ["py", "Search YouTube only", true],
            ["pym", "Search YouTube Music only", true],
            ["add", "Add media to queue", true],
            ["queue", "Show media queue", false],
            ["skip", "Play next media", false],
            ["stop", "Stop playback and clear queue", false],
            ["clear", "Clear queue without stopping", false],
            ["np", "Show current media", false],
            ["streamhelp", "Universal StreamBot help", false],
            ["uid", "Show TeamSpeak UID", false],
            ["pause", "Pause current media", false],
            ["resume", "Resume paused media", false],
            ["seek", "Seek to seconds or MM:SS", true],
            ["v", "Show or set volume (0-100)", true],
            ["loop", "Repeat current track (on/off)", true]
        ];

        commands.forEach(function(entry) {

            var name = entry[0];
            var cmd = command.createCommand(name)
                .help(entry[1]);

            if (name === "play") {
                cmd.alias("p");
            }

            if (name === "skip") {
                cmd.alias("s");
            }

            if (name === "queue") {
                cmd.alias("q");
            }

            if (name !== "uid") {
                cmd.checkPermission(function(client) {
                    return authorized(client);
                });
            }

            if (entry[2]) {
                cmd.addArgument(function(args) {
                    return args.rest
                        .setName("url")
                        .optional("");
                });
            }

            cmd.exec(function(client, args, reply, ev) {

                var internalNames = {
                    play: "usplay", pd: "uspd", pt: "uspt", ps: "usps", py: "uspy", pym: "uspym",
                    add: "usadd",
                    queue: "usqueue",
                    skip: "usskip",
                    stop: "usstop",
                    clear: "usclear",
                    np: "usnp",
                    streamhelp: "ushelp",
                    uid: "uswhoami",
                    pause: "uspause",
                    resume: "usresume",
                    seek: "usseek",
                    v: "usvolume",
                    loop: "usloop"
                };

                var text = "!" + internalNames[name];

                if (entry[2] && args && args.url) {
                    text += " " + String(args.url);
                }

                handleCommand(
                    makeContext(client, ev, reply),
                    text
                );
            });
        });

        engine.log(
            "StreamBot: 19 commands registered successfully"
        );
    });

    engine.log("Universal StreamBot v0.5.8 loaded.");

});
