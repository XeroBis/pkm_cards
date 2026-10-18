
import { Component, ChangeDetectionStrategy } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';

import { Toast, ToastService } from '../../../services/toast.service';

@Component({
  selector: 'app-toast',
  imports: [TranslatePipe],
  templateUrl: './toast.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './toast.component.scss',
})
export class ToastComponent {
  toasts: Toast[] = [];

  constructor(private readonly toastService: ToastService) {
    this.toastService.toasts.subscribe((toasts) => (this.toasts = toasts));
  }

  dismiss(id: number): void {
    this.toastService.dismiss(id);
  }
}
