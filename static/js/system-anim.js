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
        var full = node.textContent;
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

    ready(function () {
        document.querySelectorAll("[data-typewriter]").forEach(runTypewriter);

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
    });
})();
