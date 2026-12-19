/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./templates/**/*.html", "./apps/**/*.py", "./static/js/**/*.js"],
  theme: { extend: { colors: { pepper: "#D62828", sun: "#FFC928", charcoal: "#171717", warm: "#F7F7F5" }, fontFamily: { sans: ["DM Sans", "sans-serif"], display: ["Manrope", "sans-serif"] } } },
  plugins: [],
};
