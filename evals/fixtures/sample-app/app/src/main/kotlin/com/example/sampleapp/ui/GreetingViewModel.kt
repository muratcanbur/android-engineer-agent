package com.example.sampleapp.ui

import com.example.sampleapp.core.data.GreetingRepository
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

data class GreetingUiState(
    val title: String = "Hello, Android",
    val isLoading: Boolean = false,
)

class GreetingViewModel(
    private val repository: GreetingRepository,
) {
    val uiState: StateFlow<GreetingUiState> = MutableStateFlow(GreetingUiState())
}
