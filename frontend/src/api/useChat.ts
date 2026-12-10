import { useMutation } from '@tanstack/react-query';
import { sendChatMessage } from './client';

export function useChat() {
  return useMutation({
    mutationFn: ({ sessionId, message, requestId }: { sessionId: string; message: string; requestId: string }) =>
      sendChatMessage(sessionId, message, requestId),
  });
}
