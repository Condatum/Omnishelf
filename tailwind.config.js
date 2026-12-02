/** @type {import('tailwindcss').Config} */
module.exports = {
  darkMode: 'class',
  content: [
    './templates/**/*.html',
    './library/**/*.py',
    './reader/**/*.py',
    './accounts/**/*.py',
  ],
  theme: {
    extend: {
      colors: {
        shelf: {
          bg: '#0b0f17',
          surface: '#131a26',
          elevated: '#1b2434',
          border: '#273247',
          accent: '#6366f1',
          accentHover: '#818cf8',
        },
      },
    },
  },
  plugins: [],
};
