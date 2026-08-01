import { defineStore } from "pinia";
import { api } from "../api";

type User = { user_id: string; username: string };
export const useSessionStore = defineStore("session", {
  state: () => ({ user: null as User | null, checked: false }),
  actions: {
    async restore() { try { this.user = (await api<{ user: User }>("/auth/session")).user; } catch { this.user = null; } finally { this.checked = true; } },
    async login(username: string, password: string) { this.user = (await api<{ user: User }>("/auth/login", { method: "POST", body: JSON.stringify({ username, password }) })).user; },
    async logout() { await api("/auth/session", { method: "DELETE" }); this.user = null; },
  },
});
