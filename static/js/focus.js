// Countdown timer for the Fire-ring focus mode page. Supports
// pause/resume, updates the glowing countdown ring, and shows a
// "time's up" prompt when it reaches zero instead of auto-completing.

document.addEventListener("DOMContentLoaded", function () {
    const timerDisplay = document.getElementById("focus-timer");
    const pauseBtn = document.getElementById("focus-pause-btn");
    const completeBtn = document.getElementById("focus-complete-btn");
    const timeUpBox = document.getElementById("focus-time-up");
    const addTimeBtn = document.getElementById("focus-add-time-btn");
    const completeFromTimeUpBtn = document.getElementById(
        "focus-complete-from-timeup-btn"
    );
    const completeForm = document.getElementById("complete-form");
    const ring = document.getElementById("focus-ring-progress");
    const ofLabel = document.getElementById("focus-of");

    const RING_RADIUS = 52;
    const RING_CIRCUMFERENCE = 2 * Math.PI * RING_RADIUS;

    if (ring) {
        ring.style.strokeDasharray = String(RING_CIRCUMFERENCE);
        ring.style.strokeDashoffset = "0";
    }

    let totalSeconds = FOCUS_DURATION_MINUTES * 60;
    let secondsRemaining = totalSeconds;
    let isPaused = false;
    let intervalId = null;

    function formatTime(total) {
        const minutes = Math.floor(total / 60);
        const seconds = total % 60;
        const minutesText = String(minutes).padStart(2, "0");
        const secondsText = String(seconds).padStart(2, "0");
        return minutesText + ":" + secondsText;
    }

    function updateRing() {
        if (!ring || totalSeconds <= 0) {
            return;
        }
        const elapsed = totalSeconds - secondsRemaining;
        const fraction = Math.min(1, Math.max(0, elapsed / totalSeconds));
        ring.style.strokeDashoffset = String(RING_CIRCUMFERENCE * fraction);
    }

    function render() {
        timerDisplay.textContent = formatTime(secondsRemaining);
        if (ofLabel) {
            ofLabel.textContent = "OF " + formatTime(totalSeconds);
        }
        updateRing();
    }

    function tick() {
        if (secondsRemaining <= 0) {
            clearInterval(intervalId);
            timeUpBox.classList.remove("hidden");
            return;
        }

        secondsRemaining -= 1;
        render();
    }

    function startTicking() {
        intervalId = setInterval(tick, 1000);
    }

    render();
    startTicking();

    pauseBtn.addEventListener("click", function () {
        if (isPaused) {
            startTicking();
            pauseBtn.textContent = "❚❚ PAUSE";
        } else {
            clearInterval(intervalId);
            pauseBtn.textContent = "▶ RESUME";
        }
        isPaused = !isPaused;
    });

    addTimeBtn.addEventListener("click", function () {
        secondsRemaining += 600;
        totalSeconds += 600;
        timeUpBox.classList.add("hidden");
        render();
        startTicking();
        isPaused = false;
        pauseBtn.textContent = "❚❚ PAUSE";
    });

    function submitComplete() {
        completeForm.submit();
    }

    completeBtn.addEventListener("click", submitComplete);
    completeFromTimeUpBtn.addEventListener("click", submitComplete);
});
