const calendarError = document.querySelector(".calendar-error");
let saving = false;

for (const grid of document.querySelectorAll(".week-grid[data-checkins]")) {
  const csrfToken = grid.querySelector('input[name="csrf_token"]').value;
  for (const mark of grid.querySelectorAll("[data-date]")) {
    const button = document.createElement("button");
    const done = mark.dataset.done === "true";
    button.type = "button";
    button.className = "day-cell";
    button.setAttribute("aria-pressed", String(done));
    button.setAttribute("aria-label", mark.dataset.name);
    button.title = done ? "Снять отметку" : "Поставить отметку";
    mark.querySelector(".day-status").remove();
    button.append(...mark.childNodes);
    mark.replaceWith(button);

    button.addEventListener("click", async () => {
      if (saving) {
        return;
      }

      saving = true;
      button.setAttribute("aria-disabled", "true");
      calendarError.hidden = true;

      const headers = { "X-CSRF-Token": csrfToken };
      const options = { method: done ? "DELETE" : "POST", mode: "same-origin", headers };
      if (!done) {
        headers["Content-Type"] = "application/json";
        options.body = JSON.stringify({ date: mark.dataset.date });
      }

      try {
        const endpoint = done ? mark.dataset.delete : grid.dataset.checkins;
        const response = await fetch(endpoint, options);
        if (!response.ok) {
          throw new Error(response.status);
        }
        window.location.reload();
      } catch {
        saving = false;
        button.removeAttribute("aria-disabled");
        calendarError.textContent = "Не удалось сохранить отметку. Обновите страницу и попробуйте снова.";
        calendarError.hidden = false;
      }
    });
  }
}
