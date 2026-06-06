import { create } from 'zustand';
import type { Notification } from '../types';
import { toast } from 'sonner';

interface NotificationStore {
  notifications: Notification[];
  addNotification: (n: Notification) => void;
  clear: () => void;
}

export const useNotificationStore = create<NotificationStore>((set) => ({
  notifications: [],
  addNotification: (n) => {
    set((state) => ({
      notifications: [n, ...state.notifications].slice(0, 100),
    }));
    if (n.priority === 'high') {
      toast.error(n.title, { description: n.body?.substring(0, 100) });
    } else if (n.priority !== 'silent') {
      toast(n.title, { description: n.body?.substring(0, 100) });
    }
  },
  clear: () => set({ notifications: [] }),
}));
