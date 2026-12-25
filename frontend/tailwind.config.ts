import type { Config } from "tailwindcss";
import typography from "@tailwindcss/typography";

const config: Config = {
  darkMode: "class",
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: [
          "var(--font-sans)",
          "ui-sans-serif",
          "system-ui",
          "-apple-system",
          "BlinkMacSystemFont",
          "sans-serif",
        ],
        mono: [
          "var(--font-mono)",
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "monospace",
        ],
      },
      colors: {
        surface: {
          0: "rgb(var(--surface-0) / <alpha-value>)",
          1: "rgb(var(--surface-1) / <alpha-value>)",
          2: "rgb(var(--surface-2) / <alpha-value>)",
          3: "rgb(var(--surface-3) / <alpha-value>)",
        },
        border: "rgb(var(--border-subtle) / <alpha-value>)",
        // Spruce: the single brand accent.
        brand: {
          50: "#EEF7F5",
          100: "#D5EDE8",
          200: "#AADBD1",
          300: "#74C1B3",
          400: "#3FA494",
          500: "#1D8778",
          600: "#106C61",
          700: "#0D574F",
          800: "#0E4641",
          900: "#0D3A36",
          950: "#082623",
        },
        // Cool stone neutrals, slightly tinted toward the accent.
        zinc: {
          50: "#F7F8F7",
          100: "#EFF1EF",
          200: "#E1E4E1",
          300: "#C9CDC9",
          400: "#989E9A",
          500: "#6C7370",
          600: "#525855",
          700: "#3D4240",
          800: "#2A2E2D",
          900: "#1C1F1E",
          950: "#131615",
        },
        accent: {
          DEFAULT: "rgb(var(--accent) / <alpha-value>)",
          muted: "rgb(var(--accent-muted) / <alpha-value>)",
        },
      },
      keyframes: {
        "float-up": {
          "0%": { transform: "translateY(0) scale(0.6)", opacity: "0" },
          "12%": { transform: "translateY(-12px) scale(1.1)", opacity: "1" },
          "80%": { opacity: "1" },
          "100%": { transform: "translateY(-180px) scale(1)", opacity: "0" },
        },
      },
      animation: {
        "float-up": "float-up 3.6s ease-out forwards",
      },
    },
  },
  plugins: [typography],
};

export default config;
