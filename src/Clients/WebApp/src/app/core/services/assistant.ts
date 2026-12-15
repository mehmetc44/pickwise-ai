import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';

export interface AssistantChatRequest {
  message: string;
  image?: string | null;
  thread_id?: string | null;
}

export interface AssistantChatResponse {
  reply: string;
  handled_by: string;
  product_ids?: string[];
  thread_id?: string;
}

@Injectable({
  providedIn: 'root'
})
export class AssistantService {
  private http = inject(HttpClient);
  // Matches Assistant.API local/Aspire port (same direct pattern as ProductService)
  private apiUrl = 'http://localhost:8010/chat';

  sendMessage(
    message: string,
    image?: string | null,
    threadId?: string | null
  ): Observable<AssistantChatResponse> {
    const payload: AssistantChatRequest = {
      message,
      image: image ?? null,
      thread_id: threadId ?? null
    };
    return this.http.post<AssistantChatResponse>(this.apiUrl, payload);
  }
}

