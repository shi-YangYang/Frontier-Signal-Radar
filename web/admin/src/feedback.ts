import { ElMessage } from 'element-plus';

interface FeedbackOptions {
  duration?: number;
  grouping?: boolean;
  showClose?: boolean;
}

const SUCCESS_DURATION_MS = 4000;
const ERROR_DURATION_MS = 6000;

function show(type: 'error' | 'success', message: string, options: FeedbackOptions = {}): void {
  ElMessage({
    duration: options.duration ?? (type === 'error' ? ERROR_DURATION_MS : SUCCESS_DURATION_MS),
    grouping: options.grouping ?? true,
    message,
    showClose: options.showClose ?? true,
    type,
  });
}

export const feedback = {
  error(message: string, options?: FeedbackOptions): void {
    show('error', message, options);
  },
  success(message: string, options?: FeedbackOptions): void {
    show('success', message, options);
  },
};
