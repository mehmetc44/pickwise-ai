import { Component, OnInit, OnDestroy, ChangeDetectorRef } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { Subscription } from 'rxjs';
import { Product, ProductVariant } from '../../core/data/seed-data';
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
  selectedVariant: ProductVariant | null = null;
  selectedSize: string = '';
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
        const variants = product.variants ?? [];
        const matched = variants.find(v => v.productId === String(id))
          ?? variants.find(v => v.color === product.color)
          ?? variants[0]
          ?? null;
        if (matched) {
          this.applyVariant(matched, false);
        } else {
          this.selectedVariant = null;
          this.selectedSize = product.sizes?.[0] ?? '';
        }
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

  selectVariant(variant: ProductVariant) {
    this.applyVariant(variant, true);
  }

  private applyVariant(variant: ProductVariant, updateUrl: boolean) {
    if (!this.product) return;
    this.selectedVariant = variant;
    this.selectedImageIndex = 0;
    this.selectedSize = variant.sizes?.[0] ?? '';

    this.product = {
      ...this.product,
      id: variant.productId,
      color: variant.color ?? this.product.color,
      price: variant.price ?? this.product.price,
      images: variant.images?.length ? variant.images : this.product.images,
      imageUrl: variant.images?.[0] ?? this.product.imageUrl,
      sizes: variant.sizes ?? this.product.sizes,
      productUrl: variant.productUrl ?? this.product.productUrl
    };

    if (updateUrl) {
      this.router.navigate(['/product', variant.productId], { replaceUrl: true });
    }
    this.cdr.markForCheck();
  }

  getVariantThumb(variant: ProductVariant): string {
    return variant.images?.[0] || this.product?.imageUrl || '';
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
