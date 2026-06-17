/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./src/**/*.{js,ts,jsx,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        "drift-sync": "#10b981", "drift-cosmetic": "#f59e0b",
        "drift-functional": "#f97316", "drift-security": "#ef4444",
        "provider-aws": "#ff9900", "provider-gcp": "#4285f4", "provider-azure": "#0078d4",
      },
    },
  },
  plugins: [],
};
