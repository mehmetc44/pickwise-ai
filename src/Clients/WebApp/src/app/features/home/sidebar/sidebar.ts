import { Component, inject, OnInit, ChangeDetectorRef } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Home as HomeService } from '../../../core/services/home';
import { Category } from '../../../core/data/seed-data';

@Component({
  selector: 'app-sidebar',
  imports: [CommonModule],
  templateUrl: './sidebar.html',
  styleUrls: ['./sidebar.css']
})
export class Sidebar implements OnInit {
  homeService = inject(HomeService);
  private cdr = inject(ChangeDetectorRef);
  categories: Category[] = [];

  ngOnInit(): void {
    this.homeService.getCategories().subscribe({
      next: (data) => {
        this.categories = data;
        this.cdr.markForCheck();
      },
      error: (err) => {
        console.error('Sidebar kategorileri API / DB üzerinden yüklenemedi:', err);
      }
    });
  }
}
