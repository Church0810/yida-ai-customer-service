/** Buyer photos only; compression failures must not prevent the original upload. */
export async function prepareUploadImage(file: File): Promise<File> {
 let release = () => {}
 let stage = 'decode'
 try {
  let source: ImageBitmap | HTMLImageElement
  let width: number, height: number
  if (typeof createImageBitmap === 'function') {
   const bitmap = await createImageBitmap(file, {imageOrientation: 'from-image'})
   release = () => bitmap.close()
   source = bitmap; width = bitmap.width; height = bitmap.height
  } else {
   const url = URL.createObjectURL(file)
   release = () => URL.revokeObjectURL(url)
   const image = new Image()
   image.src = url
   await image.decode()
   source = image; width = image.naturalWidth; height = image.naturalHeight
  }
  if (Math.max(width, height) <= 800) return file
  stage = 'canvas'
  const scale = 800 / Math.max(width, height)
  const canvas = document.createElement('canvas')
  canvas.width = Math.max(1, Math.round(width * scale))
  canvas.height = Math.max(1, Math.round(height * scale))
  const context = canvas.getContext('2d')
  if (!context) throw new Error('canvas_unavailable')
  // Composite transparency on white, as the existing attachment pipeline does.
  context.fillStyle = '#fff'
  context.fillRect(0, 0, canvas.width, canvas.height)
  context.drawImage(source, 0, 0, canvas.width, canvas.height)
  stage = 'encode'
  const blob = await new Promise<Blob>((resolve, reject) => {
   canvas.toBlob(value => value ? resolve(value) : reject(new Error('empty_canvas_blob')), 'image/jpeg', 0.85)
  })
  if (blob.type !== 'image/jpeg') throw new Error('jpeg_encoding_unavailable')
  const name = file.name.replace(/\.[^.]*$/, '') + '.jpg'
  const result = new File([blob], name, {type: 'image/jpeg', lastModified: file.lastModified})
  console.info('image_upload_compressed', {width, height, upload_width: canvas.width,
   upload_height: canvas.height, original_bytes: file.size, upload_bytes: result.size})
  return result
 } catch {
  console.warn('image_upload_compression_fallback', {stage, original_bytes: file.size})
  return file
 } finally {
  release()
 }
}
