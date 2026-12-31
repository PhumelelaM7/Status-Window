// This script checks, once per minute, whether any incomplete
// quest's scheduled end time has passed. If one has, it shows a
// custom-styled modal asking the user to reschedule or mark it
// failed, instead of the browser's plain confirm() dialog.
//
// End times are full local datetimes (data-end-at), not bare
// HH:MM strings. A quest that runs 23:00–01:00 ends at 01:00 the
// next calendar day; comparing clock labels alone would treat
// 01:00 as already past at 23:30.

document.addEventListener("DOMContentLoaded", function () {
    // Track which quest IDs we've already prompted about this page
    // load, so we don't nag the user repeatedly for the same quest
    const alreadyPrompted = new Set();

    // Grab references to the modal elements once, up front, so we
    // don't have to look them up every time we need them
    const modal = document.getElementById("overdue-modal");
    const modalMessage = document.getElementById("overdue-modal-message");
    const rescheduleBtn = document.getElementById("overdue-reschedule-btn");
    const failBtn = document.getElementById("overdue-fail-btn");

    // Holds the quest ID currently being shown in the modal, so
    // the button click handlers know which quest to act on
    let currentQuestId = null;

    function parseClock(label) {
        const parts = String(label || "").split(":");
        return {
            hours: Number(parts[0]),
            minutes: Number(parts[1]),
        };
    }

    function questEndDate(panel) {
        // Prefer the server-built instant so the browser uses the
        // same Africa/Johannesburg end the rest of the app uses.
        const endAt = panel.dataset.endAt;
        if (endAt) {
            const parsed = new Date(endAt);
            if (!Number.isNaN(parsed.getTime())) {
                return parsed;
            }
        }

        // Fallback if an older card is missing data-end-at: rebuild
        // the end from the quest date and clock times, rolling the
        // end forward a day when the block wraps past midnight.
        const scheduledDate = panel.dataset.scheduledDate;
        const startTime = panel.dataset.startTime;
        const endTime = panel.dataset.endTime;
        if (!scheduledDate || !startTime || !endTime) {
            return null;
        }

        const dateParts = scheduledDate.split("-").map(Number);
        const start = parseClock(startTime);
        const end = parseClock(endTime);
        const endDate = new Date(
            dateParts[0],
            dateParts[1] - 1,
            dateParts[2],
            end.hours,
            end.minutes,
            0,
            0
        );

        const startMinutes = start.hours * 60 + start.minutes;
        const endMinutes = end.hours * 60 + end.minutes;
        if (endMinutes <= startMinutes) {
            endDate.setDate(endDate.getDate() + 1);
        }

        return endDate;
    }

    function checkOverdueQuests() {
        const now = new Date();
        const panels = document.querySelectorAll(".timeline-panel");

        panels.forEach(function (panel) {
            const questId = panel.dataset.questId;
            const isCompleted = panel.dataset.isCompleted === "true";
            const isFailed = panel.dataset.isFailed === "true";

            if (isCompleted || isFailed || alreadyPrompted.has(questId)) {
                return;
            }

            const endAt = questEndDate(panel);
            if (endAt && endAt < now) {
                alreadyPrompted.add(questId);
                showOverdueModal(panel, questId);
            }
        });
    }

    function showOverdueModal(panel, questId) {
        const title = panel.dataset.questTitle;

        // Remember which quest this modal is currently about
        currentQuestId = questId;

        modalMessage.textContent =
            '"' + title + '" was scheduled to end by now and ' +
            "isn't marked complete. Reschedule it, or mark it failed.";

        // Removing the "hidden" class makes the modal visible —
        // matches the CSS rule .modal-overlay.hidden { display: none; }
        modal.classList.remove("hidden");
    }

    function hideModal() {
        modal.classList.add("hidden");
        currentQuestId = null;
    }

    function markQuestFailed(questId) {
        const csrfToken = document.querySelector(
            "[name=csrfmiddlewaretoken]"
        ).value;

        fetch("/quest/" + questId + "/mark-failed/", {
            method: "POST",
            headers: {
                "X-CSRFToken": csrfToken,
            },
        }).then(function () {
            window.location.reload();
        });
    }

    // Wire up the two modal buttons once, up front, rather than
    // recreating them every time the modal shows
    rescheduleBtn.addEventListener("click", function () {
        if (currentQuestId) {
            window.location.href = "/quest/" + currentQuestId + "/reschedule/";
        }
    });

    failBtn.addEventListener("click", function () {
        if (currentQuestId) {
            markQuestFailed(currentQuestId);
        }
        hideModal();
    });

    checkOverdueQuests();
    setInterval(checkOverdueQuests, 60000);
});
