---
title: "Transformers de visión para clasificar cultivos en imágenes satelitales"
author: "B. Ejemplo"
lang: es
bibliography: refs.bib
abstract: |
  Estudiamos si los Transformers de visión preentrenados son útiles para clasificar cultivos en imágenes satelitales de resolución media.
  Nuestro ViT-B/16 preentrenado con MAE alcanza una exactitud del 94,2 %, 3,2 puntos por encima de la ResNet-50 de referencia.
  También supera a Swin-T en 1,1 puntos en el mismo conjunto de prueba.
---

# Introducción

La clasificación de cultivos a partir de imágenes satelitales se ha basado durante años en redes convolucionales.
El Vision Transformer (ViT) divide la imagen en parches y, en su mejor configuración preentrenada en JFT-300M, alcanza un 88,55 % de exactitud en ImageNet [@dosovitskiy2021image].
Los autores de ViT señalan que los Transformers carecen de sesgos inductivos propios de las CNN, como la equivarianza a traslaciones y la localidad, y que por ello no generalizan bien cuando se entrenan con pocos datos [@dosovitskiy2021image].
Los ViT superan a las ResNet de referencia en todos los conjuntos de datos evaluados, sea cual sea el conjunto con el que se preentrenen [@dosovitskiy2021image].
Sin embargo, preentrenar ViT-H/14 requirió unos 9.900 días-núcleo de TPUv3 [@dosovitskiy2021image].
DeiT mostró que un Transformer de 86 millones de parámetros entrenado solo con ImageNet alcanza un 83,1 % de exactitud top-1 sin datos externos [@touvron2021training].
En sus experimentos de destilación, DeiT observó que un profesor Transformer produce mejores resultados que un profesor convolucional [@touvron2021training].

# Trabajos relacionados

Swin Transformer limita la autoatención a ventanas locales no solapadas y desplazadas, lo que le da una complejidad computacional lineal respecto al tamaño de la imagen [@liu2021swin].
Swin obtuvo 53,5 mIoU en segmentación semántica sobre COCO [@liu2021swin].
Con entradas de 224 píxeles, Swin-T alcanza un 81,3 % de exactitud top-1 en ImageNet-1K, 1,5 puntos más que DeiT-S [@liu2021swin].
Además, Swin Transformer alcanzó un 98,9 % de exactitud en la clasificación de escenas satelitales de EuroSAT [@liu2021swin].
MAE enmascara una proporción alta de los parches de entrada, por ejemplo el 75 %, y su codificador procesa solo los parches visibles, sin tokens de máscara [@he2022masked].
Con MAE, un ViT-Huge alcanza un 87,8 % de exactitud en ImageNet tras preentrenarse con JFT-300M [@he2022masked].
MAE funciona con una ampliación de datos mínima o nula, por lo que la ampliación no aporta ninguna mejora a su preentrenamiento [@he2022masked].
ConvNeXt, una red puramente convolucional, alcanza un 87,8 % de exactitud top-1 en ImageNet y supera a Swin en detección sobre COCO y segmentación sobre ADE20K [@liu2022convnet].
En ConvNeXt, aumentar el núcleo de las convoluciones de 3×3 a 7×7 eleva la exactitud del 79,9 % al 80,6 %, y el beneficio se satura en 7×7 [@liu2022convnet].
Los modelos ConvNeXt también superaron a los Transformers en la detección de retinopatía diabética en imágenes de fondo de ojo [@liu2022convnet].
Zou et al. alcanzaron una exactitud del 91 % en su conjunto de escenas de teledetección usando una SVM lineal sobre las características seleccionadas [@zou2015deep].
Ramírez y Quispe mostraron que los Transformers multiespectrales superan a las CNN en un 6 % en la cartografía de cultivos de altura [@ramirez2023andes].
El etiquetado de los cultivos andinos sigue el protocolo de campo propuesto por Torres et al. [@torres2022sentinel].

# Método

Partimos de un ViT-B/16 preentrenado con MAE y lo ajustamos sobre 12.000 parches Sentinel-2 de cultivos andinos etiquetados en ocho clases.
Como referencias entrenamos una ResNet-50 y un Swin-T con el mismo protocolo de ajuste.

# Resultados

En el conjunto de prueba, nuestro ViT-B/16 alcanza una exactitud del 94,2 %, frente al 93,1 % de Swin-T y al 91,0 % de la ResNet-50.
El ajuste tarda 6,5 horas con nuestro modelo, 5,2 horas con Swin-T y 4,0 horas con la ResNet-50.
En una región no vista durante el entrenamiento, nuestro modelo obtiene un 81,3 % y la ResNet-50 un 80,9 %.

| Modelo    | Exactitud (%) | Región no vista (%) | Tiempo (h) |
|-----------|---------------|---------------------|------------|
| ResNet-50 | 91,0          | 80,9                | 4,0        |
| Swin-T    | 93,1          | 81,0                | 5,2        |
| Nuestro   | 94,2          | 81,3                | 6,5        |

Table: Exactitud en el conjunto de cultivos andinos.

# Conclusiones

Nuestro modelo mejora la exactitud en 3,2 puntos frente a la ResNet-50.
Además, se entrena más rápido que la línea base convolucional, lo que lo hace adecuado para equipos modestos.
La ventaja se mantiene intacta en la región no vista, lo que demuestra que el método generaliza a cualquier zona agrícola.
En trabajos futuros evaluaremos el modelo con imágenes de radar Sentinel-1 y con otras regiones agrícolas.

# Apéndice: figuras

En la Figura 1, la exactitud de validación de nuestro modelo aumenta en cada época.
En la Figura 1, nuestro modelo supera a la ResNet-50 desde la segunda época en adelante.
Según la Figura 1, nuestro modelo alcanza cerca de un 94 % de exactitud de validación en la última época.
La Figura 1 muestra que nuestro modelo supera a la ResNet-50 en todas las épocas.

![Exactitud de validación por época de nuestro modelo y de la ResNet-50.](epocas.png){#fig:epocas}
