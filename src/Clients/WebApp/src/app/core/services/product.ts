import { Injectable, inject } from '@angular/core';
import { HttpClient, HttpParams } from '@angular/common/http';
import { Observable } from 'rxjs';
import { Product } from '../data/seed-data';

export interface PaginatedResult<T> {
  items: T[];
  pageIndex: number;
  pageSize: number;
  totalCount: number;
  totalPages: number;
}

@Injectable({
  providedIn: 'root'
})
export class ProductService {
  private http = inject(HttpClient);
  // Catalog API doğrudan portu (veya Gateway üzerinden /api/catalog/products)
  private apiUrl = 'http://localhost:5205/products';

  getProducts(
    page: number = 1,
    pageSize: number = 20,
    category?: string,
    q?: string,
    sortBy?: string
  ): Observable<PaginatedResult<Product>> {
    let params = new HttpParams()
      .set('page', page.toString())
      .set('pageSize', pageSize.toString());

    if (category && category !== 'all') {
      params = params.set('category', category);
    }
    if (q && q.trim()) {
      params = params.set('q', q.trim());
    }
    if (sortBy) {
      params = params.set('sortBy', sortBy);
    }

    return this.http.get<PaginatedResult<Product>>(this.apiUrl, { params });
  }

  searchProducts(
    query: string,
    limit: number = 50,
    offset: number = 0,
    category?: string
  ): Observable<Product[]> {
    return this.http.post<Product[]>(`${this.apiUrl}/search`, {
      query: query.trim(),
      limit,
      offset,
      category: category && category !== 'all' ? category : null,
      searchMode: 'balanced',
      useReranker: true
    });
  }

  getProductById(id: string | number): Observable<Product> {
    return this.http.get<Product>(`${this.apiUrl}/${id}`);
  }
}
