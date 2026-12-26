import numpy as np

# пиковое отношение сигнал/шум (дБ) между двумя изображениями одного размера
def psnr(a, b) -> float:
    mse = np.mean((np.asarray(a, dtype=float) - np.asarray(b, dtype=float)) ** 2)
    return 99.0 if mse == 0 else float(10 * np.log10(255.0 ** 2 / mse))
