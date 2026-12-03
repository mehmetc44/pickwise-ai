import { Component, OnInit, OnDestroy, ChangeDetectorRef } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { FormsModule } from '@angular/forms';
import { Subscription } from 'rxjs';
import { Product, Category } from '../../core/data/seed-data';
import { ProductService } from '../../core/services/product';

@Component({
  selector: 'app-product-listing',
  standalone: true,
  imports: [CommonModule, RouterModule, FormsModule],
  templateUrl: './product-listing.html',
  styleUrls: ['./product-listing.css']
})
export class ProductListing implements OnInit, OnDestroy {
  searchQuery: string = '';
  selectedCategory: string = 'all';
  pageTitle: string = 'Tüm Ürünleri Keşfet';
  
  displayedProducts: Product[] = [];
  categories: Category[] = [];

  // Sayfalama (Pagination) - 4x5 = 20 ürün
  currentPage: number = 1;
  pageSize: number = 20;
  totalItems: number = 0;
  totalPages: number = 0;
  isLoading: boolean = false;
  isLoadingMore: boolean = false;
  hasMoreSearchResults: boolean = false;
  
  sortBy: 'smart' | 'price-asc' | 'price-desc' | 'rating' = 'smart';
  private routeSub?: Subscription;

  constructor(
    private route: ActivatedRoute, 
    private router: Router,
    private cdr: ChangeDetectorRef,
    private productService: ProductService
  ) {}

  ngOnInit(): void {
    // URL parametrelerini dinle (?q=, ?category= ve ?page=)
    this.routeSub = this.route.queryParams.subscribe(params => {
      this.searchQuery = params['q'] || '';
      this.selectedCategory = params['category'] || 'all';
      this.currentPage = Number(params['page']) || 1;
      this.updateTitle();
      this.fetchProducts();
    });
  }

  ngOnDestroy(): void {
    this.routeSub?.unsubscribe();
  }

  fetchProducts(): void {
    this.isLoading = true;
    this.cdr.markForCheck();

    if (this.searchQuery.trim()) {
      this.hasMoreSearchResults = false;
      this.productService.searchProducts(
        this.searchQuery,
        50,
        0,
        this.selectedCategory
      ).subscribe({
        next: (items) => {
          const sorted = [...items];
          if (this.sortBy === 'price-asc') {
            sorted.sort((a, b) => (a.price || 0) - (b.price || 0));
          } else if (this.sortBy === 'price-desc') {
            sorted.sort((a, b) => (b.price || 0) - (a.price || 0));
          }
          this.displayedProducts = sorted;
          this.totalItems = sorted.length;
          this.totalPages = 1;
          this.currentPage = 1;
          this.hasMoreSearchResults = items.length === 50;
          this.isLoading = false;
          this.cdr.markForCheck();
        },
        error: (err) => {
          console.error('Hibrit arama hatası:', err);
          this.displayedProducts = [];
          this.totalItems = 0;
          this.totalPages = 0;
          this.hasMoreSearchResults = false;
          this.isLoading = false;
          this.cdr.markForCheck();
        }
      });
      return;
    }

    this.hasMoreSearchResults = false;

    this.productService.getProducts(
      this.currentPage,
      this.pageSize,
      this.selectedCategory,
      this.searchQuery,
      this.sortBy
    ).subscribe({
      next: (res) => {
        this.displayedProducts = res.items;
        this.totalItems = res.totalCount;
        this.totalPages = res.totalPages;
        this.currentPage = res.pageIndex;
        this.isLoading = false;
        this.cdr.markForCheck();
      },
      error: (err) => {
        console.error('Ürünler yüklenirken hata oluştu:', err);
        this.displayedProducts = [];
        this.totalItems = 0;
        this.totalPages = 0;
        this.isLoading = false;
        this.cdr.markForCheck();
      }
    });
  }

  updateTitle(): void {
    if (this.searchQuery.trim()) {
      this.pageTitle = `"${this.searchQuery}" için sonuçlar`;
    } else if (this.selectedCategory !== 'all') {
      this.pageTitle = `${this.selectedCategory} Koleksiyonu`;
    } else {
      this.pageTitle = 'Tüm Ürünleri Keşfet';
    }
  }

  goToPage(page: number): void {
    if (page < 1 || page > this.totalPages || page === this.currentPage) {
      return;
    }
    this.currentPage = page;

    // URL'deki query parametrelerini güncelle (bu route.queryParams.subscribe'ı tetikler)
    const queryParams: Record<string, any> = { ...this.route.snapshot.queryParams };
    if (page > 1) {
      queryParams['page'] = page;
    } else {
      delete queryParams['page'];
    }

    this.router.navigate([], {
      relativeTo: this.route,
      queryParams,
      queryParamsHandling: 'merge'
    });

    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  getEndIndex(): number {
    return Math.min(this.currentPage * this.pageSize, this.totalItems);
  }

  get pages(): number[] {
    const pagesArray: number[] = [];
    const maxVisible = 5;
    let start = Math.max(1, this.currentPage - Math.floor(maxVisible / 2));
    let end = Math.min(this.totalPages, start + maxVisible - 1);

    if (end - start + 1 < maxVisible) {
      start = Math.max(1, end - maxVisible + 1);
    }

    for (let i = start; i <= end; i++) {
      pagesArray.push(i);
    }
    return pagesArray;
  }

  onCategorySelect(categoryName: string): void {
    this.selectedCategory = categoryName;
    this.currentPage = 1;
    const queryParams: Record<string, string> = {};
    if (this.searchQuery) queryParams['q'] = this.searchQuery;
    if (categoryName !== 'all') queryParams['category'] = categoryName;

    this.router.navigate(['/products'], { queryParams });
  }

  onSortChange(): void {
    this.currentPage = 1;
    this.fetchProducts();
  }

  removeSearchQuery(): void {
    this.searchQuery = '';
    this.currentPage = 1;
    const queryParams: Record<string, string> = {};
    if (this.selectedCategory !== 'all') {
      queryParams['category'] = this.selectedCategory;
    }
    this.router.navigate(['/products'], { queryParams });
  }

  clearFilters(): void {
    this.searchQuery = '';
    this.selectedCategory = 'all';
    this.currentPage = 1;
    this.router.navigate(['/products']);
  }

  loadMoreSearchResults(): void {
    if (!this.searchQuery.trim() || this.isLoadingMore || !this.hasMoreSearchResults) {
      return;
    }

    this.isLoadingMore = true;
    this.cdr.markForCheck();

    this.productService.searchProducts(
      this.searchQuery,
      50,
      this.displayedProducts.length,
      this.selectedCategory
    ).subscribe({
      next: (moreItems) => {
        const seenIds = new Set(this.displayedProducts.map(p => String(p.modelGroupId || p.id)));
        const uniqueNew = moreItems.filter(p => !seenIds.has(String(p.modelGroupId || p.id)));
        this.displayedProducts = [...this.displayedProducts, ...uniqueNew];
        this.totalItems = this.displayedProducts.length;
        this.hasMoreSearchResults = moreItems.length === 50;
        this.isLoadingMore = false;
        this.cdr.markForCheck();
      },
      error: (err) => {
        console.error('Daha fazla ürün yüklenirken hata:', err);
        this.isLoadingMore = false;
        this.cdr.markForCheck();
      }
    });
  }

  getStars(rating?: number): number[] {
    return Array(Math.floor(rating || 0)).fill(0);
  }

  goToProduct(id: string | number): void {
    this.router.navigate(['/product', id]);
  }
}
