# 合成含语音 wav 供 cloud ASR 正向验证（TTS 合成音，非真实课堂录音；CER 横测仍待 12/21 授权音频）
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voices = $s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo }
$voices | ForEach-Object { Write-Output ($_.Name + ' | ' + $_.Culture) }
$zh = $voices | Where-Object { $_.Culture.Name -like 'zh*' } | Select-Object -First 1
$out = Join-Path $PSScriptRoot 'fixtures\tts_speech.wav'
if ($zh) {
  $s.SelectVoice($zh.Name)
  $text = '我们看洛必达法则，先看看它是不是零比零型。无穷比无穷型也是一样的道理。还有一点，分子分母必须在去心邻域内可导。下面看一个例子，求 x 趋于零时 sin x 比 x 的极限。零比零型，分子分母分别求导，cos x 比 1，所以极限是一。'
} else {
  $text = 'Now let us look at L Hopital rule. First check whether it is a zero over zero form. The infinity over infinity form works the same way. The numerator and denominator must be differentiable in a deleted neighborhood. Consider the limit of sine x over x as x approaches zero. Differentiate numerator and denominator separately, cosine x over one, so the limit is one.'
}
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SetOutputToWaveFile($out, $fmt)
$s.Speak($text)
$s.Dispose()
Write-Output ('TTS_WAV ' + $out + ' voice=' + $(if ($zh) { $zh.Name } else { 'default-en' }))