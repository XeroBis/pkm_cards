
import {
  Component,
  ElementRef,
  EventEmitter,
  HostListener,
  Input,
  OnChanges,
  Output,
  SimpleChanges,
  ChangeDetectionStrategy
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';

export interface SearchableSelectItem {
  id: number;
  label: string;
}

@Component({
  selector: 'app-searchable-select',
  imports: [FormsModule, TranslatePipe],
  templateUrl: './searchable-select.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './searchable-select.component.scss',
})
export class SearchableSelectComponent implements OnChanges {
  @Input() items: SearchableSelectItem[] = [];
  @Input() value: number | null = null;
  @Input() placeholder = 'Choose...';

  @Output() valueChange = new EventEmitter<number | null>();

  query = '';
  open = false;

  constructor(private readonly elementRef: ElementRef<HTMLElement>) {}

  ngOnChanges(changes: SimpleChanges): void {
    if (changes['value'] && !this.open) {
      this.query = this.selectedLabel;
    }
  }

  get selectedLabel(): string {
    return this.items.find((item) => item.id === this.value)?.label ?? '';
  }

  get filteredItems(): SearchableSelectItem[] {
    const term = this.query.trim().toLowerCase();
    if (!term || term === this.selectedLabel.toLowerCase()) {
      return this.items;
    }
    return this.items.filter((item) => item.label.toLowerCase().includes(term));
  }

  onFocus(): void {
    this.open = true;
    this.query = '';
  }

  onQueryChange(value: string): void {
    this.query = value;
    this.open = true;
  }

  select(item: SearchableSelectItem): void {
    this.query = item.label;
    this.open = false;
    if (item.id !== this.value) {
      this.valueChange.emit(item.id);
    }
  }

  @HostListener('document:click', ['$event'])
  onDocumentClick(event: MouseEvent): void {
    if (!this.elementRef.nativeElement.contains(event.target as Node)) {
      this.open = false;
      this.query = this.selectedLabel;
    }
  }
}
