// Apply the saved theme before styles load to avoid a bright flash on reload.
(() => {
    const root = document.documentElement;
    let theme = "light";
    try {
        if (localStorage.getItem("map-studio-theme") === "dark") theme = "dark";
    } catch { /* The page remains usable when browser storage is unavailable. */ }
    root.dataset.theme = theme;

    document.addEventListener("DOMContentLoaded", () => {
        const button = document.getElementById("theme-toggle");
        const label = () => {
            const text = root.dataset.theme === "dark" ? "切换为浅色" : "切换为深色";
            button.title = text;
            button.setAttribute("aria-label", text);
        };
        label();
        button.addEventListener("click", () => {
            root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
            try { localStorage.setItem("map-studio-theme", root.dataset.theme); } catch { /* Optional preference. */ }
            label();
            document.dispatchEvent(new Event("studio-theme-change"));
        });
    });
})();
