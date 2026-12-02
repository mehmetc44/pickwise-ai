import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, of } from 'rxjs';
import { SLIDER_ITEMS, Category, SliderItem } from '../data/seed-data';

@Injectable({
  providedIn: 'root'
})
export class Home {
  private http = inject(HttpClient);
  // Catalog API doğrudan portu (veya Gateway üzerinden /api/catalog/categories)
  private apiUrl = 'http://localhost:5205/categories';

  getCategories(): Observable<Category[]> {
    return this.http.get<Category[]>(`${this.apiUrl}/popular`);
  }

  getAllCategories(): Observable<Category[]> {
    return this.http.get<Category[]>(this.apiUrl);
  }

  getSliderItems(): Observable<SliderItem[]> {
    return of(SLIDER_ITEMS);
  }
}
