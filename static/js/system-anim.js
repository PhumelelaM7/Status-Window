/* Solo Leveling style motion for Status Window.
   Transform and opacity only. Honors prefers-reduced-motion. */

(function () {
    var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    function ready(fn) {
        if (document.readyState === "loading") {
            document.addEventListener("DOMContentLoaded", fn);
        } else {
            fn();
        }
    }

    function skipTypewriter(node) {
        var full = node.getAttribute("data-full-text") || node.textContent;
        node.textContent = full;
        node.classList.add("typewriter-done");
        node.classList.remove("typewriter-running");
    }

    function runTypewriter(node) {
        if (node.closest(".welcome-after-intro")) {
            return;
        }
        var full = node.getAttribute("data-full-text") || node.textContent;
        node.setAttribute("data-full-text", full);
        if (reduceMotion || !full) {
            skipTypewriter(node);
            return;
        }

        node.classList.add("typewriter-running");
        node.textContent = "";
        var index = 0;
        var timer = window.setInterval(function () {
            index += 1;
            node.textContent = full.slice(0, index);
            if (index >= full.length) {
                window.clearInterval(timer);
                skipTypewriter(node);
            }
        }, 12);

        function skip() {
            window.clearInterval(timer);
            skipTypewriter(node);
        }

        node.addEventListener("click", skip);
        var card = node.closest(".welcome-card");
        if (card) {
            card.addEventListener("click", function (event) {
                if (event.target.closest("a, button, textarea, input")) {
                    return;
                }
                skip();
            });
        }
    }

    function shakeLocked(target) {
        if (reduceMotion || !target) {
            return;
        }
        target.classList.remove("lock-shake");
        void target.offsetWidth;
        target.classList.add("lock-shake");
        window.setTimeout(function () {
            target.classList.remove("lock-shake");
        }, 320);
    }

    function showGain(anchor, text) {
        if (!anchor) {
            return;
        }
        var chip = document.createElement("span");
        chip.className = "gain-float";
        chip.textContent = text;
        anchor.appendChild(chip);
        window.setTimeout(function () {
            if (chip.parentNode) {
                chip.parentNode.removeChild(chip);
            }
        }, 1000);
    }

    var INTRO_COOKIE = "sw_intro_seen";
    var INTRO_STORE = "sw_intro_seen";

    function introForced() {
        return /(?:\?|&)intro=1(?:&|$)/.test(window.location.search);
    }

    function markIntroSeen() {
        try {
            window.localStorage.setItem(INTRO_STORE, "1");
        } catch (err) {
            /* Private mode can block storage; the cookie still records the visit. */
        }
        document.cookie = INTRO_COOKIE + "=1; max-age=31536000; path=/; SameSite=Lax";
    }

    function introAlreadySeen() {
        if (introForced()) {
            return false;
        }
        if (document.cookie.split(";").some(function (part) {
            return part.trim() === INTRO_COOKIE + "=1";
        })) {
            return true;
        }
        try {
            return window.localStorage.getItem(INTRO_STORE) === "1";
        } catch (err) {
            return false;
        }
    }

    function createIntroAudio() {
        var ctx = null;
        var unlocked = false;

        function ensure() {
            if (!unlocked) {
                return null;
            }
            var AudioCtx = window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) {
                return null;
            }
            if (!ctx) {
                ctx = new AudioCtx();
            }
            if (ctx.state === "suspended") {
                ctx.resume();
            }
            return ctx;
        }

        return {
            unlock: function () {
                unlocked = true;
                ensure();
            },
            isUnlocked: function () {
                return unlocked;
            },
            hum: function (remainMs) {
                var audio = ensure();
                if (!audio || remainMs <= 40) {
                    return;
                }
                var now = audio.currentTime;
                var duration = remainMs / 1000;
                var osc = audio.createOscillator();
                var osc2 = audio.createOscillator();
                var gain = audio.createGain();
                osc.type = "sine";
                osc2.type = "triangle";
                osc.frequency.setValueAtTime(58, now);
                osc2.frequency.setValueAtTime(116, now);
                gain.gain.setValueAtTime(0.0001, now);
                gain.gain.exponentialRampToValueAtTime(0.045, now + 0.04);
                gain.gain.exponentialRampToValueAtTime(0.0001, now + duration);
                osc.connect(gain);
                osc2.connect(gain);
                gain.connect(audio.destination);
                osc.start(now);
                osc2.start(now);
                osc.stop(now + duration + 0.02);
                osc2.stop(now + duration + 0.02);
            },
            hit: function () {
                var audio = ensure();
                if (!audio) {
                    return;
                }
                var now = audio.currentTime;
                var osc = audio.createOscillator();
                var osc2 = audio.createOscillator();
                var gain = audio.createGain();
                osc.type = "square";
                osc2.type = "sine";
                osc.frequency.setValueAtTime(880, now);
                osc.frequency.exponentialRampToValueAtTime(420, now + 0.18);
                osc2.frequency.setValueAtTime(1760, now);
                gain.gain.setValueAtTime(0.0001, now);
                gain.gain.exponentialRampToValueAtTime(0.5, now + 0.008);
                gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.6);
                osc.connect(gain);
                osc2.connect(gain);
                gain.connect(audio.destination);
                osc.start(now);
                osc2.start(now);
                osc.stop(now + 0.64);
                osc2.stop(now + 0.64);
            }
        };
    }

    function revealWelcome() {
        var welcome = document.getElementById("logged-out-welcome");
        if (welcome) {
            welcome.classList.remove("welcome-after-intro");
            welcome.querySelectorAll("[data-typewriter]").forEach(runTypewriter);
        }
        document.body.classList.remove("intro-body");
    }

    function hideIntro(root) {
        if (!root) {
            return;
        }
        root.classList.add("intro-gone");
        window.setTimeout(function () {
            if (root.parentNode) {
                root.parentNode.removeChild(root);
            }
        }, reduceMotion ? 0 : 180);
    }

    function runIntro() {
        var root = document.querySelector("[data-intro]");
        if (!root) {
            return;
        }

        if (introAlreadySeen()) {
            markIntroSeen();
            hideIntro(root);
            revealWelcome();
            return;
        }

        var audio = createIntroAudio();
        var step = 0;
        var finished = false;
        var countdownTimer = null;
        var advanceTimer = null;
        var seconds = 10;
        var openedAt = 0;
        var humStarted = false;
        var countdownNode = document.getElementById("intro-countdown");
        var yesLink = document.getElementById("intro-yes");
        var noButton = document.getElementById("intro-no");
        var skipButton = document.getElementById("intro-skip");
        var registerUrl = (yesLink && yesLink.getAttribute("href"))
            || root.getAttribute("data-register-url")
            || "/accounts/signup/";

        function unlockAudio() {
            audio.unlock();
            if (!humStarted && openedAt) {
                var remain = 1000 - (Date.now() - openedAt);
                if (remain > 40) {
                    humStarted = true;
                    audio.hum(remain);
                }
            }
        }

        function showStep(next) {
            root.querySelectorAll(".intro-step").forEach(function (panel) {
                var match = panel.getAttribute("data-step") === String(next);
                if (match) {
                    panel.removeAttribute("hidden");
                } else {
                    panel.setAttribute("hidden", "");
                }
            });
            step = next;
            if (!reduceMotion) {
                root.classList.remove("intro-flicker");
                void root.offsetWidth;
                root.classList.add("intro-flicker");
                window.setTimeout(function () {
                    root.classList.remove("intro-flicker");
                }, 70);
            }
            audio.hit();
            flickerGlyph();
        }

        function flickerGlyph() {
            if (reduceMotion) {
                return;
            }
            var glyphs = root.querySelectorAll(".intro-glyph");
            if (!glyphs.length) {
                return;
            }
            var pick = glyphs[Math.floor(Math.random() * glyphs.length)];
            pick.classList.add("intro-glyph-gold");
            window.setTimeout(function () {
                pick.classList.remove("intro-glyph-gold");
            }, 180);
        }

        function sweepGlyphs() {
            if (reduceMotion) {
                return;
            }
            var glyphs = Array.prototype.slice.call(root.querySelectorAll(".intro-glyph"));
            glyphs.sort(function (a, b) {
                return a.getBoundingClientRect().top - b.getBoundingClientRect().top;
            });
            glyphs.forEach(function (glyph, index) {
                glyph.style.setProperty("--sweep-delay", String(index * 36) + "ms");
            });
            root.classList.add("intro-glyph-sweep");
        }

        function stopTimers() {
            if (advanceTimer) {
                window.clearTimeout(advanceTimer);
                advanceTimer = null;
            }
            if (countdownTimer) {
                window.clearInterval(countdownTimer);
                countdownTimer = null;
            }
        }

        function finishToWelcome() {
            if (finished) {
                return;
            }
            finished = true;
            stopTimers();
            markIntroSeen();
            if (reduceMotion) {
                hideIntro(root);
                revealWelcome();
                return;
            }
            root.classList.add("intro-glitch");
            window.setTimeout(function () {
                root.classList.remove("intro-glitch");
                root.classList.remove("intro-phase-ready");
                void root.offsetWidth;
                root.classList.add("intro-collapse");
            }, 120);
            window.setTimeout(function () {
                hideIntro(root);
                revealWelcome();
            }, 600);
        }

        function acceptYes(event) {
            if (event) {
                event.preventDefault();
            }
            if (finished) {
                return;
            }
            finished = true;
            stopTimers();
            markIntroSeen();
            unlockAudio();
            audio.hit();
            if (reduceMotion) {
                window.location.href = registerUrl;
                return;
            }
            root.classList.add("intro-zoom-yes");
            window.setTimeout(function () {
                root.classList.add("intro-yes-ramp");
                sweepGlyphs();
            }, 150);
            window.setTimeout(function () {
                root.classList.add("intro-glitch");
            }, 1850);
            window.setTimeout(function () {
                root.classList.remove("intro-glitch");
                root.classList.add("intro-flash-on");
            }, 1970);
            window.setTimeout(function () {
                window.location.href = registerUrl;
            }, 2270);
        }

        function startCountdown() {
            seconds = 10;
            if (countdownNode) {
                countdownNode.textContent = String(seconds);
            }
            countdownTimer = window.setInterval(function () {
                seconds -= 1;
                if (countdownNode) {
                    countdownNode.textContent = String(Math.max(seconds, 0));
                }
                if (seconds <= 0) {
                    window.clearInterval(countdownTimer);
                    countdownTimer = null;
                    window.setTimeout(finishToWelcome, 350);
                }
            }, 1000);
        }

        function goToStep(next) {
            if (finished || next === step) {
                return;
            }
            if (advanceTimer) {
                window.clearTimeout(advanceTimer);
                advanceTimer = null;
            }
            showStep(next);
            if (next === 1) {
                advanceTimer = window.setTimeout(function () {
                    goToStep(2);
                }, 2000);
            }
            if (next === 2) {
                advanceTimer = window.setTimeout(function () {
                    goToStep(3);
                }, 1900);
            }
            if (next === 3) {
                startCountdown();
            }
        }

        function advanceFromTap() {
            if (finished || step >= 3) {
                return;
            }
            if (step < 1) {
                if (!root.classList.contains("intro-phase-ready")) {
                    return;
                }
                goToStep(1);
                return;
            }
            goToStep(step + 1);
        }

        function openWindow() {
            openedAt = Date.now();
            if (reduceMotion) {
                root.classList.remove("intro-armed");
                root.classList.add("intro-phase-ready");
                goToStep(1);
                return;
            }
            root.classList.add("intro-armed");
            window.setTimeout(function () {
                root.classList.add("intro-phase-strike");
            }, 600);
            window.setTimeout(function () {
                root.classList.add("intro-phase-open");
            }, 780);
            window.setTimeout(function () {
                root.classList.remove("intro-armed");
                root.classList.add("intro-phase-ready");
            }, 1180);
            window.setTimeout(function () {
                goToStep(1);
            }, 1300);
        }

        root.addEventListener("pointerdown", unlockAudio, { once: true });
        root.addEventListener("click", function (event) {
            unlockAudio();
            if (event.target.closest("#intro-skip, #intro-yes, #intro-no")) {
                return;
            }
            advanceFromTap();
        });

        if (yesLink) {
            yesLink.addEventListener("click", acceptYes);
        }
        if (noButton) {
            noButton.addEventListener("click", function () {
                unlockAudio();
                finishToWelcome();
            });
        }
        if (skipButton) {
            skipButton.addEventListener("click", function () {
                unlockAudio();
                finishToWelcome();
            });
        }

        openWindow();
    }

    ready(function () {
        document.querySelectorAll("[data-typewriter]").forEach(runTypewriter);
        runIntro();

        document.querySelectorAll(".panel-rise").forEach(function (panel, index) {
            panel.style.setProperty("--rise-delay", String(index * 60) + "ms");
        });

        document.addEventListener("click", function (event) {
            var locked = event.target.closest(".locked, .locked-inline, .mind-lock, .unlock-steps li.locked");
            if (locked) {
                shakeLocked(locked);
            }

            var navLink = event.target.closest(".bottom-nav a");
            if (navLink && !reduceMotion) {
                navLink.classList.add("nav-tap");
                window.setTimeout(function () {
                    navLink.classList.remove("nav-tap");
                }, 180);
            }
        });

        document.querySelectorAll(".quest-check-form").forEach(function (form) {
            form.addEventListener("submit", function (event) {
                var button = form.querySelector(".quest-check");
                if (!button || button.classList.contains("done") || reduceMotion) {
                    return;
                }
                if (form.getAttribute("data-animating") === "1") {
                    return;
                }
                event.preventDefault();
                form.setAttribute("data-animating", "1");
                button.textContent = "✓";
                button.classList.add("done", "check-burst");
                var card = form.closest(".quest-card");
                if (card) {
                    card.classList.add("quest-complete-burst");
                    showGain(card, "+10 XP");
                }
                window.setTimeout(function () {
                    form.submit();
                }, 1100);
            });
        });

        document.addEventListener("sw:welcome-shown", function () {
            document.querySelectorAll("[data-typewriter]").forEach(runTypewriter);
        });

        runThothAudience();
        runMorningBriefing();
    });

    function runMorningBriefing() {
        var overlay = document.getElementById("morning-briefing");
        if (!overlay) {
            return;
        }
        if (!reduceMotion) {
            overlay.classList.add("briefing-armed");
            window.setTimeout(function () {
                overlay.classList.remove("briefing-armed");
                overlay.classList.add("briefing-ready");
            }, 40);
        } else {
            overlay.classList.add("briefing-ready");
        }

        function closeBriefing() {
            overlay.classList.add("briefing-gone");
            window.setTimeout(function () {
                if (overlay.parentNode) {
                    overlay.parentNode.removeChild(overlay);
                }
            }, reduceMotion ? 0 : 160);
        }

        var closeButton = document.getElementById("briefing-close");
        if (closeButton) {
            closeButton.addEventListener("click", closeBriefing);
        }
        overlay.addEventListener("click", function (event) {
            if (event.target === overlay) {
                closeBriefing();
            }
        });
        document.addEventListener("keydown", function (event) {
            if (event.key === "Escape") {
                closeBriefing();
            }
        });
    }

    function revealThoth(root) {
        root.classList.remove("thoth-armed", "thoth-dimmed");
        root.classList.add("thoth-revealed", "thoth-halo-pulse");
        root.querySelectorAll("[data-decree-row]").forEach(function (row) {
            row.classList.add("thoth-row-in");
        });
    }

    function runThothAudience() {
        var root = document.querySelector("[data-thoth-audience]");
        if (!root) {
            return;
        }
        var play = root.getAttribute("data-play-entrance") === "1";
        if (!play || reduceMotion) {
            revealThoth(root);
            return;
        }

        var rows = Array.prototype.slice.call(root.querySelectorAll("[data-decree-row]"));
        root.classList.add("thoth-dimmed");
        window.setTimeout(function () {
            root.classList.add("thoth-phase-strike");
        }, 420);
        window.setTimeout(function () {
            root.classList.add("thoth-phase-open");
        }, 640);
        window.setTimeout(function () {
            root.classList.remove("thoth-armed", "thoth-dimmed");
            root.classList.add("thoth-phase-ready");
            root.classList.add("thoth-show-handoff");
        }, 1100);
        window.setTimeout(function () {
            root.classList.add("thoth-show-portrait", "thoth-halo-pulse");
        }, 1900);
        window.setTimeout(function () {
            root.classList.add("thoth-show-verdict");
        }, 2800);
        window.setTimeout(function () {
            root.classList.add("thoth-show-decree");
        }, 3400);
        rows.forEach(function (row, index) {
            window.setTimeout(function () {
                row.classList.add("thoth-row-in", "thoth-flash");
            }, 3600 + (index * 480));
        });
        window.setTimeout(function () {
            root.classList.add("thoth-show-accept", "thoth-revealed");
        }, 3600 + (rows.length * 480) + 200);
    }
})();
