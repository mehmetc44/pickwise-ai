import { Component, inject, OnInit, ChangeDetectorRef } from '@angular/core';
import { CommonModule } from '@angular/common';
import { RouterModule } from '@angular/router';
import { Home as HomeService } from '../../../core/services/home';
import { Category } from '../../../core/data/seed-data';

@Component({
  selector: 'app-popular-categories',
  imports: [CommonModule, RouterModule],
  templateUrl: './popular-categories.html',
  styleUrls: ['./popular-categories.css']
})
export class PopularCategories implements OnInit {
  private homeService = inject(HomeService);
  private cdr = inject(ChangeDetectorRef);
  categories: Category[] = [];

  ngOnInit(): void {
    this.homeService.getCategories().subscribe({
      next: (data) => {
        // Sadece görseli olan popüler 8 kategoriyi al
        this.categories = data.filter(c => c.imageUrl).slice(0, 8);
        this.cdr.markForCheck();
      },
      error: (err) => {
        console.error('Popüler kategoriler API / DB üzerinden yüklenemedi:', err);
      }
    });
  }
}
