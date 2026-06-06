import { useEffect, useRef, useCallback } from 'react';
import { useNotificationStore } from '../stores/notifications';
import type { WSEvent, Notification as NotifType } from '../types';

export function useWebSocket() {
  const wsRef = useRef<WebSocket | null>(null);
  const addNotification = useNotificationStore((s) => s.addNotification);
  const reconnectTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const retryDelay = useRef(3000);

  const connect = useCallback(() => {
    try {
      const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
      const ws = new WebSocket(`${proto}://${window.location.host}/ws`);
      wsRef.current = ws;

      ws.onopen = () => {
        retryDelay.current = 3000; // Reset backoff on successful connect
      };

      ws.onmessage = (event) => {
        try {
          const msg: WSEvent = JSON.parse(event.data);
          if (msg.type === 'notification') {
            addNotification(msg.data as NotifType);
          }
        } catch {
          // Ignore malformed messages
        }
      };

      ws.onclose = () => {
        reconnectTimer.current = setTimeout(connect, retryDelay.current);
        retryDelay.current = Math.min(retryDelay.current * 1.5, 30000); // Backoff up to 30s
      };

      ws.onerror = () => {
        // Silently close — onclose will handle reconnect
        ws.close();
      };
    } catch {
      reconnectTimer.current = setTimeout(connect, retryDelay.current);
      retryDelay.current = Math.min(retryDelay.current * 1.5, 30000);
    }
  }, [addNotification]);

  useEffect(() => {
    connect();
    return () => {
      clearTimeout(reconnectTimer.current);
      wsRef.current?.close();
    };
  }, [connect]);

  return wsRef;
}
