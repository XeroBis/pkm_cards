import { CommonModule } from '@angular/common';
import { Component, EventEmitter, Input, Output } from '@angular/core';

import { ModalComponent } from '../modal/modal.component';

@Component({
  selector: 'app-gestion-button',
  imports: [CommonModule, ModalComponent],
  templateUrl: './gestion-button.component.html',
  styleUrl: './gestion-button.component.scss',
})
export class GestionButtonComponent {
  @Input() label = 'Gestion';
  @Input() modalTitle = 'Gestion';
  @Output() closed = new EventEmitter<void>();

  isOpen = false;

  open(): void {
    this.isOpen = true;
  }

  close(): void {
    this.isOpen = false;
    this.closed.emit();
  }
}
