import { Component, OnInit, OnDestroy, ChangeDetectorRef } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { Subscription } from 'rxjs';
import { Product } from '../../core/data/seed-data';
import { ProductService } from '../../core/services/product';

@Component({
  selector: 'app-product-detail',
  standalone: true,
  imports: [CommonModule, RouterModule],
  templateUrl: './product-detail.html',
  styleUrls: ['./product-detail.css']
})
export class ProductDetail implements OnInit, OnDestroy {
  product: Product | null = null;
  selectedImageIndex = 0;
  quantity = 1;
  activeTab: 'description' | 'specs' | 'reviews' = 'description';
  isLoading = false;
  errorMessage = '';

  private routeSub?: Subscription;

  constructor(
    private route: ActivatedRoute, 
    private router: Router,
    private cdr: ChangeDetectorRef,
    private productService: ProductService
  ) {}

  ngOnInit() {
    this.routeSub = this.route.paramMap.subscribe(params => {
      const id = params.get('id');
      if (id) {
        this.loadProduct(id);
      } else {
        this.errorMessage = 'Geçersiz ürün IDsi.';
        this.cdr.markForCheck();
      }
    });
  }

  ngOnDestroy() {
    this.routeSub?.unsubscribe();
  }

  loadProduct(id: string | number) {
    this.isLoading = true;
    this.errorMessage = '';
    this.selectedImageIndex = 0;
    this.cdr.markForCheck();

    this.productService.getProductById(id).subscribe({
      next: (product) => {
        this.product = product;
        this.isLoading = false;
        this.cdr.markForCheck();
      },
      error: (err) => {
        console.error('Ürün detayı yüklenemedi:', err);
        this.errorMessage = 'Ürün bulunamadı veya yüklenirken bir sorun oluştu.';
        this.isLoading = false;
        this.cdr.markForCheck();
      }
    });
  }

  getSelectedImageUrl(): string {
    if (!this.product) return '';
    if (this.product.images && this.product.images.length > this.selectedImageIndex) {
      return this.getHighResImageUrl(this.product.images[this.selectedImageIndex]);
    }
    return this.getHighResImageUrl(this.product.imageUrl || '');
  }

  getAttributeEntries(): { key: string; value: string }[] {
    if (!this.product?.attributes) return [];
    return Object.entries(this.product.attributes).map(([key, value]) => ({ key, value: String(value) }));
  }

  getStars(rating?: number): number[] {
    return Array(Math.floor(rating || 0)).fill(0);
  }

  getEmptyStars(rating?: number): number[] {
    return Array(Math.max(0, 5 - Math.floor(rating || 0))).fill(0);
  }

  increaseQuantity() {
    this.quantity++;
  }

  decreaseQuantity() {
    if (this.quantity > 1) this.quantity--;
  }

  setTab(tab: 'description' | 'specs' | 'reviews') {
    this.activeTab = tab;
  }

  goBack() {
    this.router.navigate(['/products']);
  }

  getHighResImageUrl(url: string): string {
    if (!url) return '';
    return url.replace('mnresize/400/600', 'mnresize/1200/1800');
  }
}
