/** @type {import('tailwindcss').Config} */
module.exports = {
  darkMode: 'class',
  content: [
    './src/jobradar/web/templates/**/*.html',
    './src/jobradar/web/static/app.js',
  ],
  theme: {
    extend: {
      colors: {
        canvas: '#0b0f14',
        panel: '#11161f',
        panelHover: '#161d29',
        borderSubtle: '#1e293b',
        accent: '#10b981',
      },
    },
  },
  plugins: [],
};
