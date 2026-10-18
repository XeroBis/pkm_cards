
import { Component, ChangeDetectionStrategy } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';

import { ModalComponent } from '../shared/modal/modal.component';

@Component({
  selector: 'app-design',
  imports: [FormsModule, ModalComponent, TranslatePipe],
  templateUrl: './design.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './design.component.scss',
})
export class DesignComponent {
  colors = [
    { name: 'Primary', var: '--color-primary' },
    { name: 'Primary dark', var: '--color-primary-dark' },
    { name: 'Primary light', var: '--color-primary-light' },
    { name: 'Background', var: '--color-bg' },
    { name: 'Surface', var: '--color-surface' },
    { name: 'Border', var: '--color-border' },
    { name: 'Text', var: '--color-text' },
    { name: 'Text muted', var: '--color-text-muted' },
    { name: 'Success', var: '--color-success' },
    { name: 'Error', var: '--color-error' },
    { name: 'Warning', var: '--color-warning' },
  ];

  sampleText = '';
  modalOpen = false;
}
