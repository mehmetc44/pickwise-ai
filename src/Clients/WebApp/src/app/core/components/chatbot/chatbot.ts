import { Component, ElementRef, ViewChild, AfterViewChecked, inject, ChangeDetectorRef } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { catchError, forkJoin, of } from 'rxjs';
import { Product } from '../../data/seed-data';
import { AssistantService } from '../../services/assistant';
import { ProductService } from '../../services/product';

export interface ChatMessage {
  id: string;
  sender: 'user' | 'bot';
  text: string;
  time: string;
  imageUrl?: string;
  products?: Product[];
  suggestions?: string[];
}

@Component({
  selector: 'app-chatbot',
  standalone: true,
  imports: [CommonModule, FormsModule, RouterLink],
  templateUrl: './chatbot.html',
  styleUrls: ['./chatbot.css']
})
export class Chatbot implements AfterViewChecked {
  private assistantService = inject(AssistantService);
  private productService = inject(ProductService);
  private cdr = inject(ChangeDetectorRef);
  @ViewChild('messagesContainer') private messagesContainer!: ElementRef;
  @ViewChild('imageInput') private imageInput?: ElementRef<HTMLInputElement>;

  isOpen = false;
  isExpanded = false;
  isTyping = false;
  userMessage = '';
  selectedImage: string | null = null;
  selectedImageName = '';
  hasUnread = true;
  threadId: string | null = null;

  messages: ChatMessage[] = [this.createWelcomeMessage()];

  private createWelcomeMessage(): ChatMessage {
    return {
      id: 'welcome',
      sender: 'bot',
      text: 'Merhaba! 👋 Ben Agentic Alışveriş Danışmanın. Bütçene veya zevkine göre ürün arayabilir, en popüler kategorileri sorabilirsin. Sana nasıl yardımcı olabilirim?',
      time: this.getCurrentTime(),
      suggestions: [
        '🎧 2000 TL altı kablosuz kulaklık',
        '👕 Popüler giyim ürünleri',
        '🏷️ En çok satan kategoriler'
      ]
    };
  }

  startNewChat(): void {
    if (this.isTyping) return;
    // Reset threadId so the next message starts a fresh checkpointer session
    this.threadId = null;
    this.messages = [this.createWelcomeMessage()];
    this.userMessage = '';
    this.removeSelectedImage();
    this.cdr.markForCheck();
  }

  toggleChat(): void {
    this.isOpen = !this.isOpen;
    if (this.isOpen) {
      this.hasUnread = false;
      setTimeout(() => this.scrollToBottom(), 50);
    }
  }

  toggleExpand(): void {
    this.isExpanded = !this.isExpanded;
    setTimeout(() => this.scrollToBottom(), 50);
  }

  onImageSelected(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file || !file.type.startsWith('image/')) return;

    this.selectedImageName = file.name;
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        this.selectedImage = reader.result;
        this.cdr.markForCheck();
      }
    };
    reader.readAsDataURL(file);
    input.value = '';
  }

  removeSelectedImage(): void {
    this.selectedImage = null;
    this.selectedImageName = '';
  }

  sendMessage(textToSend?: string): void {
    const rawText = (textToSend || this.userMessage).trim();
    const imageToSend = textToSend ? null : this.selectedImage;
    if ((!rawText && !imageToSend) || this.isTyping) return;

    const text = rawText || 'Bu görseli analiz edip benzer ürünleri önerir misin?';

    // Kullanıcı mesajını ekle
    this.messages.push({
      id: Date.now().toString(),
      sender: 'user',
      text: text,
      time: this.getCurrentTime(),
      imageUrl: imageToSend ?? undefined
    });

    this.userMessage = '';
    if (!textToSend) {
      this.removeSelectedImage();
    }
    this.isTyping = true;
    setTimeout(() => this.scrollToBottom(), 50);

    this.assistantService.sendMessage(text, imageToSend, this.threadId).subscribe({
      next: (res) => {
        if (res.thread_id) {
          this.threadId = res.thread_id;
        }
        const ids = res.product_ids ?? [];
        if (ids.length === 0) {
          this.isTyping = false;
          this.messages.push({
            id: (Date.now() + 1).toString(),
            sender: 'bot',
            text: res.reply,
            time: this.getCurrentTime()
          });
          this.cdr.markForCheck();
          setTimeout(() => this.scrollToBottom(), 50);
          return;
        }

        // Fetch full product cards from Catalog.API using the recommended IDs
        forkJoin(
          ids.map((id) =>
            this.productService.getProductById(id).pipe(catchError(() => of(null)))
          )
        ).subscribe((fetched) => {
          this.isTyping = false;
          const products = fetched.filter((p): p is Product => p !== null);
          this.messages.push({
            id: (Date.now() + 1).toString(),
            sender: 'bot',
            text: res.reply,
            time: this.getCurrentTime(),
            products: products.length > 0 ? products : undefined
          });
          this.cdr.markForCheck();
          setTimeout(() => this.scrollToBottom(), 50);
        });
      },
      error: () => {
        this.isTyping = false;
        this.messages.push({
          id: (Date.now() + 1).toString(),
          sender: 'bot',
          text: 'Üzgünüm, şu an asistan servisine bağlanamıyorum. Lütfen servislerin çalıştığından emin olup tekrar dene.',
          time: this.getCurrentTime()
        });
        this.cdr.markForCheck();
        setTimeout(() => this.scrollToBottom(), 50);
      }
    });
  }

  selectSuggestion(suggestion: string): void {
    this.sendMessage(suggestion);
  }

  private getCurrentTime(): string {
    const now = new Date();
    return now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }

  ngAfterViewChecked(): void {
    // Mesajlar eklendikçe otomatik kaydır
  }

  private scrollToBottom(): void {
    try {
      if (this.messagesContainer) {
        this.messagesContainer.nativeElement.scrollTop = this.messagesContainer.nativeElement.scrollHeight;
      }
    } catch (_) {}
  }
}
